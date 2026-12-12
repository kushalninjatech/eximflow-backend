"""Per-document retention of a workspace being deleted (ADR 0282, #73): reads what a retention
decision needs (document, direction, legal entity, customs and transport dates), stores
`retain_until` with its basis per document, and keeps or releases the documents.

Runs inside one tenant's RLS transaction like the rest of the data-rights repositories.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import cast

from sqlalchemy import Table, bindparam, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.document_constants import DocumentStatus
from app.models.customs import CustomsDeclaration
from app.models.document import Document, DocumentType
from app.models.entity import LegalEntity
from app.models.orders import PurchaseOrder, SalesOrder
from app.models.shipment import Shipment
from app.models.shipment_execution import TransportDocument
from app.repositories.data_rights import RetainedDocument

# Documents that are only placeholders, with no file of record (as in `data_rights`).
_NOT_RECORDS = (DocumentStatus.NOT_STARTED, DocumentStatus.REQUESTED, DocumentStatus.DRAFT)

_CANCELLED_DECLARATION = "cancelled"


@dataclass(frozen=True)
class RetentionRecord:
    """A current document of record, with what its retention depends on."""

    id: uuid.UUID
    document_type: str
    category: str
    record_date: date
    direction: str | None  # of its shipment, else its sales or purchase order
    entity_country: str | None  # the legal entity of its shipment or order
    fiscal_year_start_month: int | None
    shipment_id: uuid.UUID | None


@dataclass(frozen=True)
class DeclarationDates:
    shipment_id: uuid.UUID
    country: str
    direction: str
    declared_on: date | None
    cleared_on: date | None
    exited_on: date | None


@dataclass(frozen=True)
class StoredRetention:
    id: uuid.UUID
    retain_until: date
    basis: str
    start_assumed: bool


@dataclass(frozen=True)
class RetentionSummaryRow:
    document_type: str
    basis: str
    count: int
    retain_until_max: date
    start_assumed: bool


class RetentionRepository:
    """Per-document retention of a workspace being deleted (ADR 0282): reads what the decision
    needs, stores `retain_until` with its basis, and keeps or releases the documents."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def records(self, *, missing_only: bool) -> list[RetentionRecord]:
        """Current documents of record (one query); `missing_only`: those without a decision."""
        entity_id = func.coalesce(Shipment.entity_id, SalesOrder.entity_id, PurchaseOrder.entity_id)
        stmt = (
            select(
                Document.id,
                Document.document_type_code,
                DocumentType.category,
                Document.issued_on,
                Document.received_at,
                Document.created_at,
                func.coalesce(
                    Shipment.trade_direction,
                    SalesOrder.trade_direction,
                    PurchaseOrder.trade_direction,
                ).label("direction"),
                LegalEntity.country,
                LegalEntity.fiscal_year_start_month,
                Document.shipment_id,
            )
            .join(DocumentType, DocumentType.code == Document.document_type_code)
            .outerjoin(Shipment, Shipment.id == Document.shipment_id)
            .outerjoin(SalesOrder, SalesOrder.id == Document.sales_order_id)
            .outerjoin(PurchaseOrder, PurchaseOrder.id == Document.purchase_order_id)
            .outerjoin(LegalEntity, LegalEntity.id == entity_id)
            .where(Document.is_current, Document.status.not_in([s.value for s in _NOT_RECORDS]))
        )
        if missing_only:
            stmt = stmt.where(Document.retain_until.is_(None))
        return [
            RetentionRecord(
                id=r.id,
                document_type=r.document_type_code,
                category=r.category,
                record_date=r.issued_on or (r.received_at or r.created_at).date(),
                direction=r.direction,
                entity_country=r.country,
                fiscal_year_start_month=r.fiscal_year_start_month,
                shipment_id=r.shipment_id,
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def default_entity(self) -> tuple[str, int] | None:
        """(country, fiscal year start month) of the workspace's default legal entity."""
        row = (
            await self.db.execute(
                select(LegalEntity.country, LegalEntity.fiscal_year_start_month)
                .where(LegalEntity.is_default)
                .limit(1)
            )
        ).first()
        return (row.country, row.fiscal_year_start_month) if row is not None else None

    async def declarations(self, shipment_ids: Sequence[uuid.UUID]) -> list[DeclarationDates]:
        """The shipments' customs declarations that aren't cancelled."""
        if not shipment_ids:
            return []
        stmt = select(
            CustomsDeclaration.shipment_id,
            CustomsDeclaration.country,
            CustomsDeclaration.trade_direction,
            CustomsDeclaration.declaration_date,
            CustomsDeclaration.cleared_on,
            CustomsDeclaration.exited_on,
        ).where(
            CustomsDeclaration.shipment_id.in_(list(shipment_ids)),
            CustomsDeclaration.status != _CANCELLED_DECLARATION,
        )
        return [
            DeclarationDates(
                r.shipment_id,
                r.country,
                r.trade_direction,
                r.declaration_date,
                r.cleared_on,
                r.exited_on,
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def on_board_dates(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, date]:
        """The latest on-board date of each shipment's transport documents."""
        if not shipment_ids:
            return {}
        stmt = (
            select(TransportDocument.shipment_id, func.max(TransportDocument.on_board_date))
            .where(
                TransportDocument.shipment_id.in_(list(shipment_ids)),
                TransportDocument.on_board_date.is_not(None),
            )
            .group_by(TransportDocument.shipment_id)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all() if r[1] is not None}

    async def store(self, decisions: Sequence[StoredRetention]) -> None:
        table = cast(Table, Document.__table__)
        stmt = (
            update(table)
            .where(table.c.id == bindparam("b_id"))
            .values(
                retain_until=bindparam("b_until"),
                retention_basis=bindparam("b_basis"),
                retention_start_assumed=bindparam("b_assumed"),
            )
        )
        for start in range(0, len(decisions), 500):
            await self.db.execute(
                stmt,
                [
                    {
                        "b_id": d.id,
                        "b_until": d.retain_until,
                        "b_basis": d.basis,
                        "b_assumed": d.start_assumed,
                    }
                    for d in decisions[start : start + 500]
                ],
            )

    async def clear(self) -> int:
        """Forgets every stored decision (a cancelled deletion)."""
        result = await self.db.execute(
            update(Document)
            .where(Document.retain_until.is_not(None))
            .values(retain_until=None, retention_basis=None, retention_start_assumed=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def keep(self, today: date) -> list[RetainedDocument]:
        """Current documents of record whose retention runs through `today` or later, unlinked from
        everything that is about to be deleted."""
        stmt = select(Document.id, Document.storage_key, Document.retain_until).where(
            Document.is_current,
            Document.status.not_in([s.value for s in _NOT_RECORDS]),
            Document.retain_until.is_not(None),
            Document.retain_until >= today,
        )
        kept = [
            RetainedDocument(r.id, r.storage_key, r.retain_until)
            for r in (await self.db.execute(stmt)).all()
        ]
        for start in range(0, len(kept), 500):
            await self.db.execute(
                update(Document)
                .where(Document.id.in_([d.id for d in kept[start : start + 500]]))
                .values(
                    shipment_id=None,
                    sales_order_id=None,
                    purchase_order_id=None,
                    quotation_id=None,
                    received_via_message_id=None,
                    supersedes_id=None,
                )
            )
        return kept

    async def expired(self, today: date) -> list[RetainedDocument]:
        """Retained documents whose retention ended before `today`."""
        stmt = select(Document.id, Document.storage_key, Document.retain_until).where(
            Document.retain_until.is_not(None), Document.retain_until < today
        )
        return [
            RetainedDocument(r.id, r.storage_key, r.retain_until)
            for r in (await self.db.execute(stmt)).all()
        ]

    async def kept_keys(self, today: date) -> set[str]:
        """Files of documents still retained on `today` (files are shared by content)."""
        stmt = select(Document.storage_key).where(
            Document.retain_until.is_not(None), Document.retain_until >= today
        )
        return set((await self.db.execute(stmt)).scalars())

    async def summary(self, today: date) -> list[RetentionSummaryRow]:
        """Documents kept per type and basis, counting retention that runs through `today`."""
        stmt = (
            select(
                Document.document_type_code,
                Document.retention_basis,
                func.count(),
                func.max(Document.retain_until),
                func.bool_or(Document.retention_start_assumed),
            )
            .where(Document.retain_until.is_not(None), Document.retain_until >= today)
            .group_by(Document.document_type_code, Document.retention_basis)
            .order_by(Document.document_type_code, Document.retention_basis)
        )
        return [
            RetentionSummaryRow(r[0], r[1] or "default", int(r[2]), r[3], bool(r[4]))
            for r in (await self.db.execute(stmt)).all()
        ]
