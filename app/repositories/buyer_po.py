"""Buyer purchase orders captured on sales orders, their lines and differences (ADR 0136), and the
reads the comparison needs (the accepted quotation's lines with SKUs, the PO document and its page
words), tenant-scoped through RLS."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sell_constants import BuyerPoStatus
from app.models.buyer_po import BuyerPoDifference, BuyerPoLine, BuyerPurchaseOrder
from app.models.document import Document, DocumentPage
from app.models.orders import Quotation, QuotationLine, Requirement, SalesOrderLine
from app.models.product import Product
from app.repositories.base import BaseRepository


class BuyerPoRepository(BaseRepository[BuyerPurchaseOrder]):
    model = BuyerPurchaseOrder

    async def locked(self, buyer_po_id: uuid.UUID) -> BuyerPurchaseOrder | None:
        stmt = (
            select(BuyerPurchaseOrder)
            .where(BuyerPurchaseOrder.id == buyer_po_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def current(
        self, sales_order_id: uuid.UUID, *, lock: bool = False
    ) -> BuyerPurchaseOrder | None:
        stmt = select(BuyerPurchaseOrder).where(
            BuyerPurchaseOrder.sales_order_id == sales_order_id,
            BuyerPurchaseOrder.status == BuyerPoStatus.CURRENT.value,
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_order(self, sales_order_id: uuid.UUID) -> builtins.list[BuyerPurchaseOrder]:
        stmt = (
            select(BuyerPurchaseOrder)
            .where(BuyerPurchaseOrder.sales_order_id == sales_order_id)
            .order_by(BuyerPurchaseOrder.revision_no.desc())
        )
        return builtins.list((await self.db.execute(stmt)).scalars())

    async def last_revision(self, sales_order_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(BuyerPurchaseOrder.revision_no), 0)).where(
            BuyerPurchaseOrder.sales_order_id == sales_order_id
        )
        return int((await self.db.execute(stmt)).scalar_one())


class BuyerPoLineRepository(BaseRepository[BuyerPoLine]):
    model = BuyerPoLine

    async def for_pos(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[BuyerPoLine]]:
        out: dict[uuid.UUID, builtins.list[BuyerPoLine]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(BuyerPoLine)
            .where(BuyerPoLine.buyer_po_id.in_(list(set(ids))))
            .order_by(BuyerPoLine.buyer_po_id, BuyerPoLine.line_no)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.buyer_po_id].append(row)
        return out

    async def replace(self, buyer_po_id: uuid.UUID, rows: Sequence[BuyerPoLine]) -> None:
        await self.db.execute(delete(BuyerPoLine).where(BuyerPoLine.buyer_po_id == buyer_po_id))
        self.db.add_all(rows)
        await self.db.flush()


class BuyerPoDifferenceRepository(BaseRepository[BuyerPoDifference]):
    model = BuyerPoDifference

    async def for_pos(
        self, ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, builtins.list[BuyerPoDifference]]:
        out: dict[uuid.UUID, builtins.list[BuyerPoDifference]] = defaultdict(list)
        if not ids:
            return out
        stmt = (
            select(BuyerPoDifference)
            .where(BuyerPoDifference.buyer_po_id.in_(list(set(ids))))
            .order_by(BuyerPoDifference.buyer_po_id, BuyerPoDifference.position)
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        for row in (await self.db.execute(stmt)).scalars():
            out[row.buyer_po_id].append(row)
        return out

    async def add_all(self, rows: Sequence[BuyerPoDifference]) -> None:
        self.db.add_all(rows)
        await self.db.flush()


@dataclass(frozen=True, slots=True)
class BaselineLine:
    line_no: int
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal | None
    product_id: uuid.UUID | None
    sku: str | None


@dataclass(frozen=True, slots=True)
class QuotationFacts:
    id: uuid.UUID
    ref: str
    revision: int
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    payment_terms: str | None
    valid_until: date | None


@dataclass(frozen=True, slots=True)
class DocumentFacts:
    id: uuid.UUID
    sales_order_id: uuid.UUID | None
    archived: bool
    render_status: str
    document_type_code: str
    from_inbox: bool
    filename: str


class BuyerPoLookupRepository:
    """What the comparison and the reader read from other modules."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def quotation(self, quotation_id: uuid.UUID) -> QuotationFacts | None:
        q = await self.db.get(Quotation, quotation_id)
        if q is None:
            return None
        return QuotationFacts(
            q.id,
            q.ref,
            q.revision,
            q.currency,
            q.incoterm,
            q.incoterm_place,
            q.payment_terms,
            q.valid_until,
        )

    async def quotation_lines(self, quotation_id: uuid.UUID) -> builtins.list[BaselineLine]:
        stmt = (
            select(QuotationLine, Product.sku)
            .outerjoin(Product, Product.id == QuotationLine.product_id)
            .where(QuotationLine.quotation_id == quotation_id)
            .order_by(QuotationLine.line_no)
        )
        return [
            BaselineLine(
                ln.line_no, ln.description, ln.quantity, ln.unit, ln.unit_price, ln.product_id, sku
            )
            for ln, sku in (await self.db.execute(stmt)).all()
        ]

    async def sales_order_lines(self, sales_order_id: uuid.UUID) -> builtins.list[BaselineLine]:
        stmt = (
            select(SalesOrderLine, Product.sku)
            .outerjoin(Product, Product.id == SalesOrderLine.product_id)
            .where(SalesOrderLine.sales_order_id == sales_order_id)
            .order_by(SalesOrderLine.line_no)
        )
        return [
            BaselineLine(
                ln.line_no, ln.description, ln.quantity, ln.unit, ln.unit_price, ln.product_id, sku
            )
            for ln, sku in (await self.db.execute(stmt)).all()
        ]

    async def documents_requested(self, requirement_id: uuid.UUID | None) -> builtins.list[str]:
        if requirement_id is None:
            return []
        stmt = select(Requirement.documents_requested).where(Requirement.id == requirement_id)
        found = (await self.db.execute(stmt)).scalar_one_or_none()
        return builtins.list(found or [])

    async def document(self, document_id: uuid.UUID) -> DocumentFacts | None:
        return (await self.documents([document_id])).get(document_id)

    async def documents(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, DocumentFacts]:
        unique = builtins.list(set(ids))
        if not unique:
            return {}
        stmt = select(Document).where(Document.id.in_(unique))
        return {
            doc.id: DocumentFacts(
                doc.id,
                doc.sales_order_id,
                doc.archived_at is not None,
                doc.render_status,
                doc.document_type_code,
                doc.received_via_message_id is not None,
                doc.original_filename,
            )
            for doc in (await self.db.execute(stmt)).scalars()
        }

    async def page_words(self, document_id: uuid.UUID) -> builtins.list[tuple[int, Any]]:
        """(page number, the page's word boxes as stored) in page order."""
        stmt = (
            select(DocumentPage.page_number, DocumentPage.words)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return [(row[0], row[1]) for row in (await self.db.execute(stmt)).all()]

    async def live_products(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        unique = builtins.list(set(ids))
        if not unique:
            return set()
        stmt = select(Product.id).where(Product.id.in_(unique), Product.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars())
