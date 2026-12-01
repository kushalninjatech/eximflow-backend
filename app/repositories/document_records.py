"""Documents as records (ADRs 0094, 0095): a document's versions, what else is current for the same
record and type, the findings that block finalising it, the messages still waiting to send it,
and the log of changes to the data behind a generated document. Tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from sqlalchemy import select

from app.core.constants import OutboxStatus
from app.core.rules_constants import DiscrepancyStatus, Severity
from app.models.check import Discrepancy
from app.models.compose import DocumentDataOverride, GeneratedDocument
from app.models.document import Document
from app.models.messaging import OutboundMessage
from app.models.outbox import OutboxItem
from app.repositories.base import BaseRepository
from app.repositories.document import SUBJECT_COLUMNS

_WAITING = (OutboxStatus.PENDING.value, OutboxStatus.DISPATCHING.value)


class DocumentRecordRepository(BaseRepository[Document]):
    model = Document

    async def lineage(self, lineage_id: uuid.UUID, *, lock: bool = False) -> list[Document]:
        """Every version, newest first (locked together for a lineage-wide change)."""
        stmt = (
            select(Document)
            .where(Document.lineage_id == lineage_id)
            .order_by(Document.version.desc())
        )
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def other_current(
        self,
        *,
        subject: str,
        subject_id: uuid.UUID,
        type_code: str,
        exclude_lineage: uuid.UUID,
    ) -> Document | None:
        """Another current document of this type on this record (each record has one)."""
        column = SUBJECT_COLUMNS[subject]
        stmt = (
            select(Document)
            .where(
                column == subject_id,
                Document.document_type_code == type_code,
                Document.is_current.is_(True),
                Document.lineage_id != exclude_lineage,
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def open_blocking_on(self, document_id: uuid.UUID) -> builtins.list[Discrepancy]:
        """Open blocking findings of the document check whose subject is this document."""
        stmt = (
            select(Discrepancy)
            .where(
                Discrepancy.subject_document_id == document_id,
                Discrepancy.status == DiscrepancyStatus.OPEN,
                Discrepancy.severity == Severity.BLOCKING,
            )
            .order_by(Discrepancy.rule_name, Discrepancy.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def waiting_messages(
        self, document_ids: Sequence[uuid.UUID]
    ) -> builtins.list[OutboundMessage]:
        """Messages that attach one of these documents and haven't left yet."""
        if not document_ids:
            return []
        stmt = (
            select(OutboundMessage)
            .join(OutboxItem, OutboxItem.id == OutboundMessage.outbox_item_id)
            .where(
                OutboundMessage.attachments.overlap(list(document_ids)),
                OutboxItem.status.in_(_WAITING),
            )
            .order_by(OutboundMessage.created_at, OutboundMessage.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def generated_for(
        self, document_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, GeneratedDocument]:
        """The generated rows of these documents, by document id (one query)."""
        if not document_ids:
            return {}
        stmt = select(GeneratedDocument).where(
            GeneratedDocument.document_id.in_(list(document_ids))
        )
        return {g.document_id: g for g in (await self.db.execute(stmt)).scalars()}


class DocumentDataOverrideRepository(BaseRepository[DocumentDataOverride]):
    model = DocumentDataOverride

    async def for_lineage(
        self, document_ids: Sequence[uuid.UUID], *, limit: int = 500
    ) -> builtins.list[DocumentDataOverride]:
        """The change log of a document's versions, newest first."""
        if not document_ids:
            return []
        stmt = (
            select(DocumentDataOverride)
            .where(DocumentDataOverride.document_id.in_(list(document_ids)))
            .order_by(DocumentDataOverride.created_at.desc(), DocumentDataOverride.id.desc())
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def add_all(self, rows: Sequence[DocumentDataOverride]) -> None:
        self.db.add_all(list(rows))
        await self.db.flush()
