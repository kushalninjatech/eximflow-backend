"""Documents as records (DOC-02, DOC-05, W-07; ADR 0094).

- Attach an upload to any record of the subject registry: shipments, sales orders and purchase
  orders keep their document columns (so the document enters required-document and check logic);
  every other record (party, product, LC, invoice...) gets a file link.
- Edit the metadata a person owns: type, number, date, issuer and the shipment / order links.
  Type and links belong to the document (every version); number, date and issuer to the version
  edited, which must be the current one. A generated document's type, number, date and links are
  owned by its data and its record; a finalised document is read-only.
- Archive: the whole document (every version) is archived and its current version stops being
  current, so every "current documents" reader (required documents, checks, drafting) leaves it
  out without knowing about archives. A finalised document is a record and is revised, never
  archived; a message still waiting to send it blocks (409 `has_dependents`); a pending
  "finalize document" approval is closed.

Order of answers on a write (ADR 0074 amendment 1): role (403), the document in this workspace
(404), archived (409), finalised (409), then the `If-Match` version (412/428).
"""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from typing import Any, Protocol

from app.core import clock, copy
from app.core.access_policy import cost_documents_visible
from app.core.approval_constants import ActionType
from app.core.constants import AuditAction
from app.core.document_constants import OTHER_DOCUMENT_TYPE, DocumentSource
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    UnprocessableError,
    ValidationFailedError,
)
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.document import Document
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.archive import Dependents
from app.repositories.document import DocumentRepositories
from app.repositories.document_records import DocumentRecordRepository
from app.schemas.document import (
    DocumentRead,
    DocumentUpdate,
    DocumentUploadMeta,
    DocumentUploadResult,
    UploadedFile,
)
from app.schemas.pagination import Page
from app.services.document_guards import document_name, ensure_writable
from app.services.document_service import DocumentService, ShipmentFactsHook
from app.services.file_service import FileService
from app.services.record_support import (
    ensure_can_see_archived,
    ensure_no_dependents,
    jsonable,
)
from app.services.subject_access import SubjectAccess, ensure_not_archived

SUBJECT = "document"
# Subjects a document names in its own columns (ADR 0040); the rest are file links (ADR 0075).
TRADE_SUBJECTS: dict[SubjectType, str] = {
    SubjectType.SHIPMENT: "shipment_id",
    SubjectType.SALES_ORDER: "sales_order_id",
    SubjectType.PURCHASE_ORDER: "purchase_order_id",
}
_LINKS = ("shipment_id", "sales_order_id", "purchase_order_id")
_LINEAGE_FIELDS = ("document_type_code", *_LINKS)
_VERSION_FIELDS = ("doc_number", "issued_on", "issuer_party_id", "issuer_name")
# What a generated document's own flows decide (its data, its record).
_GENERATED_FIXED = ("document_type_code", "doc_number", "issued_on", *_LINKS)


class PendingApprovals(Protocol):
    """Closes a subject's pending approvals of one action (`ApprovalService.close_pending`)."""

    async def close_pending(
        self,
        subject_type: str,
        subject_id: uuid.UUID,
        action_type: ActionType,
        *,
        actor: Any,
        done: bool,
        reason: str,
    ) -> list[uuid.UUID]: ...


class DocumentRecordService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        documents: DocumentService,
        files: FileService,
        repos: DocumentRepositories,
        records: DocumentRecordRepository,
        approvals: PendingApprovals,
        audit: AuditRepository,
        events: EventRepository,
        *,
        shipment_facts: ShipmentFactsHook | None = None,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._documents = documents
        self._files = files
        self._r = repos
        self._records = records
        self._approvals = approvals
        self._audit = audit
        self._events = events
        self._shipment_facts = shipment_facts

    # ---------------------------------------------------------------- reads

    async def list(
        self,
        *,
        shipment_id: uuid.UUID | None,
        sales_order_id: uuid.UUID | None,
        purchase_order_id: uuid.UUID | None,
        document_type_code: str | None,
        status: Any,
        include_superseded: bool,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> Page[DocumentRead]:
        ensure_can_see_archived(self._access.permissions, include_archived)
        rows, next_cursor = await self._r.documents.search(
            shipment_id=shipment_id,
            sales_order_id=sales_order_id,
            purchase_order_id=purchase_order_id,
            type_code=document_type_code,
            status=status.value if status else None,
            include_superseded=include_superseded,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
            hide_cost=not cost_documents_visible(self._access.policy),
            # --- #258 bank statement files are for finance readers
            hide_types=()
            if Permission.FINANCE_READ in self._access.permissions
            else ("BANK_STATEMENT",),
        )
        return Page(items=[DocumentRead.model_validate(d) for d in rows], next_cursor=next_cursor)

    # ---------------------------------------------------------------- upload to any record

    async def upload(
        self,
        meta: DocumentUploadMeta,
        file: UploadedFile,
        *,
        subject_type: SubjectType | None,
        subject_id: uuid.UUID | None,
    ) -> DocumentUploadResult:
        """`POST /documents`, optionally on any record of the registry (W-07, PTY-03i)."""
        if (subject_type is None) != (subject_id is None):
            raise ValidationFailedError(
                copy.RECORDS["subject_pair"], details={"field": "subject_type"}
            )
        if subject_type is None or subject_id is None:
            await self._check_replaces(meta)
            return await self._documents.upload(meta, file)
        if any(getattr(meta, f) is not None for f in _LINKS) or meta.replaces_document_id:
            raise ValidationFailedError(
                copy.DOCUMENT_RECORDS["subject_conflict"], details={"field": "subject_type"}
            )
        column = TRADE_SUBJECTS.get(subject_type)
        if column is not None:
            await self._access.require(subject_type, subject_id, write=True)
            return await self._documents.upload(meta.model_copy(update={column: subject_id}), file)
        read, created = await self._files.upload(
            subject_type, subject_id, label=None, meta=meta, file=file
        )
        doc = await self._require(read.document_id)
        return DocumentUploadResult(document=DocumentRead.model_validate(doc), created=created)

    async def _check_replaces(self, meta: DocumentUploadMeta) -> None:
        """A new version of an archived document is refused (restore it first); a finalised one
        may get a corrected file as its next version (that is how received documents are
        revised: the finalised version stays as it was)."""
        if meta.replaces_document_id is None:
            return
        doc = await self._r.documents.get_doc(meta.replaces_document_id)
        if doc is not None:
            ensure_not_archived(doc.archived_at)

    # ---------------------------------------------------------------- edit metadata

    async def update(
        self, document_id: uuid.UUID, data: DocumentUpdate, *, expected_version: int
    ) -> DocumentRead:
        doc = await self._require(document_id, lock=True)
        ensure_writable(doc)
        ensure_version(expected_version, doc.row_version)
        if not doc.is_current:
            raise ConflictError(
                copy.DOCUMENT_RECORDS["not_current"], details={"code": "not_current"}
            )
        sent = data.model_fields_set
        wanted = {f: getattr(data, f) for f in sent}
        changed = {f: v for f, v in wanted.items() if getattr(doc, f) != v}
        if not changed:
            return DocumentRead.model_validate(doc)
        if doc.source == DocumentSource.GENERATED.value:
            fixed = sorted(f for f in changed if f in _GENERATED_FIXED)
            if fixed:
                raise ConflictError(
                    copy.DOCUMENT_RECORDS["generated_field"].format(fields=", ".join(fixed)),
                    details={"code": "generated_document", "fields": fixed},
                )
        await self._validate(doc, changed)
        lineage = await self._records.lineage(doc.lineage_id, lock=True)
        before_shipment = doc.shipment_id
        changes: dict[str, dict[str, object]] = {
            f: {"from": jsonable(getattr(doc, f)), "to": jsonable(v)} for f, v in changed.items()
        }
        for version in lineage:
            for field, value in changed.items():
                if field in _LINEAGE_FIELDS or version.id == doc.id:
                    setattr(version, field, value)
            if version.id == doc.id or any(f in _LINEAGE_FIELDS for f in changed):
                version.row_version += 1
                version.updated_by = self._ctx.actor_id
        await self._records.flush()
        await self._records.refresh(doc)
        line = copy.DOCUMENT_RECORDS["updated"].format(name=document_name(doc))
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=line[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type="document.updated",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={
                "fields": sorted(changed),
                "document_type_code": doc.document_type_code,
                "shipment_id": str(doc.shipment_id) if doc.shipment_id else None,
                "line": line,
            },
        )
        for shipment_id in {before_shipment, doc.shipment_id}:
            await self._shipment_changed(shipment_id)
        return DocumentRead.model_validate(doc)

    async def _validate(self, doc: Document, changed: dict[str, Any]) -> None:
        if "document_type_code" in changed:
            code = changed["document_type_code"]
            found = await self._r.types.get_by_code(code)
            if found is None or not found.is_active:
                raise ValidationFailedError(
                    copy.DOCUMENTS["unknown_type"].format(code=code),
                    details={"field": "document_type_code"},
                )
        for field, kind in (
            ("shipment_id", SubjectType.SHIPMENT),
            ("sales_order_id", SubjectType.SALES_ORDER),
            ("purchase_order_id", SubjectType.PURCHASE_ORDER),
        ):
            target = changed.get(field)
            if target is None:
                continue
            try:
                await self._access.require(kind, target, write=True)
            except NotFoundError:
                raise UnprocessableError(
                    copy.DOCUMENT_RECORDS["link_missing"].format(
                        what=copy.SUBJECT_LABELS[kind.value].lower()
                    ),
                    details={"code": "linked_record", "field": field},
                ) from None
        issuer = changed.get("issuer_party_id")
        if issuer is not None:
            try:
                await self._access.require(SubjectType.PARTY, issuer)
            except NotFoundError:
                raise UnprocessableError(
                    copy.DOCUMENT_RECORDS["issuer_missing"],
                    details={"code": "linked_record", "field": "issuer_party_id"},
                ) from None
        # One current document per record and type (the upload rules of ADR 0030 rely on it).
        code = changed.get("document_type_code", doc.document_type_code)
        if code == OTHER_DOCUMENT_TYPE:
            return
        for field, subject in zip(
            _LINKS, ("shipment", "sales_order", "purchase_order"), strict=True
        ):
            if field not in changed and "document_type_code" not in changed:
                continue
            target = changed.get(field, getattr(doc, field))
            if target is None:
                continue
            other = await self._records.other_current(
                subject=subject, subject_id=target, type_code=code, exclude_lineage=doc.lineage_id
            )
            if other is not None:
                raise ConflictError(
                    copy.DOCUMENT_RECORDS["duplicate"].format(
                        name=copy.DOCUMENT_TYPES.get(code, code).lower()
                    ),
                    details={"code": "duplicate_document", "document_id": str(other.id)},
                )

    # ---------------------------------------------------------------- archive

    async def archive(self, document_id: uuid.UUID) -> None:
        doc = await self._require(document_id, lock=True)
        ensure_writable(doc)
        lineage = await self._records.lineage(doc.lineage_id, lock=True)
        if any(v.locked_at is not None for v in lineage if v.is_current):
            raise ConflictError(
                copy.DOCUMENT_RECORDS["locked"], details={"code": "document_locked"}
            )
        ensure_no_dependents(
            await self._waiting_messages([v.id for v in lineage]),
            message=copy.DOCUMENT_RECORDS["queued_message"],
        )
        now = clock.now()
        for version in lineage:
            version.archived_at = now
            version.is_current = False
            version.row_version += 1
            version.updated_by = self._ctx.actor_id
        await self._records.flush()
        for version in lineage:
            await self._approvals.close_pending(
                SUBJECT,
                version.id,
                ActionType.FINALIZE_DOCUMENT,
                actor=None,
                done=False,
                reason=copy.DOCUMENT_RECORDS["archived_cancel"],
            )
        line = copy.DOCUMENT_RECORDS["archived"].format(name=document_name(doc))
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=doc.id,
            summary=line[:500],
            changes={"archived_at": {"from": None, "to": now.isoformat()}},
        )
        await self._events.append(
            self._ctx,
            type="document.archived",
            subject_type=SUBJECT,
            subject_id=doc.id,
            payload={
                "lineage_id": str(doc.lineage_id),
                "document_type_code": doc.document_type_code,
                "shipment_id": str(doc.shipment_id) if doc.shipment_id else None,
                "line": line,
            },
        )
        await self._shipment_changed(doc.shipment_id)

    async def _waiting_messages(
        self, document_ids: builtins.list[uuid.UUID]
    ) -> builtins.list[Dependents]:
        by_kind: dict[SubjectType, builtins.list[uuid.UUID]] = defaultdict(list)
        for message in await self._records.waiting_messages(document_ids):
            by_kind[SubjectType(message.subject_type)].append(message.subject_id)
        out: builtins.list[Dependents] = []
        for kind, ids in sorted(by_kind.items()):
            labels = await self._access.visible((kind, i) for i in ids)
            refs = sorted({labels[(kind, i)].label for i in ids if (kind, i) in labels})
            out.append(Dependents(kind, len(ids), refs[:5]))
        return out

    # ---------------------------------------------------------------- helpers

    async def _require(self, document_id: uuid.UUID, *, lock: bool = False) -> Document:
        doc = await self._r.documents.get_doc(document_id, lock=lock)
        if doc is None or (
            doc.document_type_code == "BANK_STATEMENT"  # --- #258
            and Permission.FINANCE_READ not in self._access.permissions
        ):
            raise NotFoundError(
                copy.DOCUMENTS["not_found"], context={"document_id": str(document_id)}
            )
        return doc

    async def _shipment_changed(self, shipment_id: uuid.UUID | None) -> None:
        if self._shipment_facts is not None and shipment_id is not None:
            await self._shipment_facts.facts_changed(shipment_id)
