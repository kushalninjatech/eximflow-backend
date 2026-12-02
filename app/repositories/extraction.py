"""Document reading runs, auto-accept thresholds, AI analysis of findings, and the reads the
check workflow needs (current documents of a shipment with their fields). Tenant-scoped by RLS."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.extraction_constants import ACTIVE_EXTRACTION_STATUSES, ExtractionTrigger
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker, tenant_session
from app.models.document import Document, DocumentField
from app.models.extraction import DiscrepancyAIReview, ExtractionRun, ExtractionThreshold
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.base import BaseRepository
from app.repositories.check import CheckRuleRepository, CheckRunRepository, DiscrepancyRepository
from app.repositories.document import DocumentRepositories
from app.repositories.letter_of_credit import (
    LCAmendmentRepository,
    LCConditionRepository,
    LCRequiredDocumentRepository,
    LetterOfCreditRepository,
)
from app.repositories.party import ContactRepository
from app.repositories.product import ProductDGRepository
from app.repositories.shipment import ShipmentRepositories


class ExtractionRunRepository(BaseRepository[ExtractionRun]):
    model = ExtractionRun

    async def latest_for_document(self, document_id: uuid.UUID) -> ExtractionRun | None:
        """The document's latest reading. Shadow readings (ADR 0212) are never the document's."""
        stmt = (
            select(ExtractionRun)
            .where(
                ExtractionRun.document_id == document_id,
                ExtractionRun.trigger != ExtractionTrigger.SHADOW.value,
            )
            .order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def active_for_document(self, document_id: uuid.UUID) -> ExtractionRun | None:
        stmt = select(ExtractionRun).where(
            ExtractionRun.document_id == document_id,
            ExtractionRun.status.in_([s.value for s in ACTIVE_EXTRACTION_STATUSES]),
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def latest_types(self, document_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        """The type each document was last read as (for documents uploaded as OTHER)."""
        ids = list(document_ids)
        if not ids:
            return {}
        stmt = (
            select(ExtractionRun.document_id, ExtractionRun.document_type_code)
            .where(
                ExtractionRun.document_id.in_(ids),
                ExtractionRun.document_type_code.is_not(None),
                ExtractionRun.trigger != ExtractionTrigger.SHADOW.value,
            )
            .order_by(ExtractionRun.created_at)
        )
        out: dict[uuid.UUID, str] = {}
        for document_id, code in (await self.db.execute(stmt)).all():
            if code is not None:
                out[document_id] = code
        return out


class ExtractionThresholdRepository(BaseRepository[ExtractionThreshold]):
    model = ExtractionThreshold

    async def all_thresholds(self) -> builtins.list[ExtractionThreshold]:
        stmt = select(ExtractionThreshold).order_by(ExtractionThreshold.field_key)
        return list((await self.db.execute(stmt)).scalars())

    async def by_keys(self, keys: Iterable[str]) -> dict[str, ExtractionThreshold]:
        wanted = set(keys)
        if not wanted:
            return {}
        stmt = select(ExtractionThreshold).where(ExtractionThreshold.field_key.in_(wanted))
        return {t.field_key: t for t in (await self.db.execute(stmt)).scalars()}

    async def get_by_key(self, field_key: str, *, lock: bool = False) -> ExtractionThreshold | None:
        stmt = select(ExtractionThreshold).where(ExtractionThreshold.field_key == field_key)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class DiscrepancyAIReviewRepository(BaseRepository[DiscrepancyAIReview]):
    model = DiscrepancyAIReview

    async def exists(self, discrepancy_id: uuid.UUID, fingerprint: str) -> bool:
        stmt = select(DiscrepancyAIReview.id).where(
            DiscrepancyAIReview.discrepancy_id == discrepancy_id,
            DiscrepancyAIReview.fingerprint == fingerprint,
        )
        return (await self.db.execute(stmt)).first() is not None

    async def for_discrepancies(
        self, ids: Iterable[uuid.UUID]
    ) -> builtins.list[DiscrepancyAIReview]:
        wanted = list(ids)
        if not wanted:
            return []
        stmt = (
            select(DiscrepancyAIReview)
            .where(DiscrepancyAIReview.discrepancy_id.in_(wanted))
            .order_by(DiscrepancyAIReview.created_at)
        )
        return list((await self.db.execute(stmt)).scalars())


class ShipmentDocumentReadRepository(BaseRepository[Document]):
    """Current documents of a shipment and their fields, for the check workflow's field matrix."""

    model = Document

    async def current_for_shipment(self, shipment_id: uuid.UUID) -> builtins.list[Document]:
        stmt = (
            select(Document)
            .where(Document.shipment_id == shipment_id, Document.is_current.is_(True))
            .order_by(Document.document_type_code, Document.created_at, Document.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def fields_for(
        self, document_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[DocumentField]]:
        ids = list(document_ids)
        out: dict[uuid.UUID, builtins.list[DocumentField]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(DocumentField)
            .where(DocumentField.document_id.in_(ids))
            .order_by(DocumentField.field_key, DocumentField.row_index.nulls_first())
        )
        for f in (await self.db.execute(stmt)).scalars():
            out[f.document_id].append(f)
        return out


@dataclass(frozen=True, slots=True)
class ExtractionRepositories:
    runs: ExtractionRunRepository
    thresholds: ExtractionThresholdRepository
    reviews: DiscrepancyAIReviewRepository
    shipment_documents: ShipmentDocumentReadRepository
    audit: AuditRepository
    events: EventRepository

    @classmethod
    def for_session(cls, db: AsyncSession) -> ExtractionRepositories:
        return cls(
            runs=ExtractionRunRepository(db),
            thresholds=ExtractionThresholdRepository(db),
            reviews=DiscrepancyAIReviewRepository(db),
            shipment_documents=ShipmentDocumentReadRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )


@dataclass(frozen=True, slots=True)
class WorkflowRepositories:
    """Everything the document reading and document check workflows touch, on one session."""

    extraction: ExtractionRepositories
    documents: DocumentRepositories
    shipments: ShipmentRepositories
    contacts: ContactRepository
    product_dg: ProductDGRepository
    approvals: ApprovalRepositories
    check_rules: CheckRuleRepository
    check_runs: CheckRunRepository
    discrepancies: DiscrepancyRepository
    lcs: LetterOfCreditRepository
    lc_documents: LCRequiredDocumentRepository
    lc_conditions: LCConditionRepository
    lc_amendments: LCAmendmentRepository

    @classmethod
    def for_session(cls, db: AsyncSession) -> WorkflowRepositories:
        return cls(
            extraction=ExtractionRepositories.for_session(db),
            documents=DocumentRepositories.for_session(db),
            shipments=ShipmentRepositories.from_session(db),
            contacts=ContactRepository(db),
            product_dg=ProductDGRepository(db),
            approvals=ApprovalRepositories.on(db),
            check_rules=CheckRuleRepository(db),
            check_runs=CheckRunRepository(db),
            discrepancies=DiscrepancyRepository(db),
            lcs=LetterOfCreditRepository(db),
            lc_documents=LCRequiredDocumentRepository(db),
            lc_conditions=LCConditionRepository(db),
            lc_amendments=LCAmendmentRepository(db),
        )


type WorkflowScope = Callable[[TenantContext], AbstractAsyncContextManager[WorkflowRepositories]]


def workflow_scope(sessions: SessionMaker) -> WorkflowScope:
    """Short tenant transactions for workflows: one per `async with`, each RLS-scoped. No
    transaction is held across a model call."""

    @asynccontextmanager
    async def scope(ctx: TenantContext) -> AsyncIterator[WorkflowRepositories]:
        async with tenant_session(ctx, sessions) as session:
            yield WorkflowRepositories.for_session(session)

    return scope
