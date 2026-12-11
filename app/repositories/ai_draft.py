"""Draft with AI offers (`ai_drafts`) and what a draft reads from other modules (#94)."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_draft import AIDraft
from app.models.document import Document, DocumentPage
from app.models.message import Message
from app.models.orders import (
    Quotation,
    QuotationLine,
    Requirement,
    RequirementLine,
    SalesOrder,
    SalesOrderLine,
)
from app.models.party import Party
from app.models.payments import Invoice, PaymentAllocation
from app.models.product import Product
from app.models.reference import HsHeading, Port
from app.models.shipment import Booking, Shipment, ShipmentLine
from app.models.tenant import Tenant
from app.repositories.base import BaseRepository


class AIDraftRepository(BaseRepository[AIDraft]):
    model = AIDraft

    async def mine(self, draft_id: uuid.UUID, user_id: uuid.UUID) -> AIDraft | None:
        """The caller's own draft, locked (another user's draft is not found)."""
        stmt = (
            select(AIDraft)
            .where(AIDraft.id == draft_id, AIDraft.user_id == user_id)
            .with_for_update()
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()


@dataclass(frozen=True, slots=True)
class MessageFacts:
    id: uuid.UUID
    thread_id: uuid.UUID
    channel: str
    subject: str | None
    preview: str
    body_text_key: str | None
    from_name: str | None
    from_address: str | None
    sent_at: datetime


@dataclass(frozen=True, slots=True)
class DocumentFacts:
    id: uuid.UUID
    render_status: str
    filename: str


@dataclass(frozen=True, slots=True)
class RequirementFacts:
    id: uuid.UUID
    ref: str
    customer_id: uuid.UUID | None
    source_message_id: uuid.UUID | None
    notes: str | None
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OrderLineFacts:
    """A quotation or sales order line as far as a draft needs it (#96)."""

    product_id: uuid.UUID | None
    unit: str
    unit_price: Decimal | None
    unit_cost: Decimal | None
    supplier_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class OrderFacts:
    """A quotation or sales order the draft follows (#96)."""

    id: uuid.UUID
    ref: str
    customer_id: uuid.UUID | None
    currency: str
    incoterm: str | None
    incoterm_place: str | None
    payment_terms: str | None
    lines: tuple[OrderLineFacts, ...]


@dataclass(frozen=True, slots=True)
class PortFacts:
    """A port of the shipment and its IANA time zone (None when the reference has none)."""

    unlocode: str
    name: str
    time_zone: str | None


@dataclass(frozen=True, slots=True)
class ShipmentLineFacts:
    id: uuid.UUID
    line_no: int
    description: str
    product_name: str | None
    sku: str | None


@dataclass(frozen=True, slots=True)
class ShipmentFacts:
    """What a booking or packing-list draft reads from the shipment (#694)."""

    id: uuid.UUID
    ref: str
    pol: PortFacts | None
    pod: PortFacts | None
    lines: tuple[ShipmentLineFacts, ...]
    booking_id: uuid.UUID | None  # the current booking
    carrier_id: uuid.UUID | None
    forwarder_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class InvoiceFacts:
    """The invoice a credit or debit note is drafted for (#697): only its currency is used."""

    id: uuid.UUID
    ref: str | None
    currency: str
    status: str
    # --- #878: a credit note drafted from a receipt takes its amount from here, never the text.
    outstanding_amount: Decimal | None = None


@dataclass(frozen=True, slots=True)
class QuotationLineFacts:
    """A quotation line a cost sheet or buyer's response line is mapped to (#878)."""

    id: uuid.UUID
    line_no: int
    product_id: uuid.UUID | None
    description: str
    unit: str


class DraftSourceRepository:
    """Reads for building a draft's source (RLS scopes every query to the tenant)."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def workspace_country(self, tenant_id: uuid.UUID) -> str | None:
        """The workspace's own country (#97: the tariff a product's HS code is for)."""
        stmt = select(Tenant.country).where(Tenant.id == tenant_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def hs_headings(self, codes: builtins.list[str]) -> dict[str, str]:
        """#97: the 4-digit headings of our nomenclature among `codes` -> description."""
        if not codes:
            return {}
        stmt = select(HsHeading.code, HsHeading.description).where(HsHeading.code.in_(codes))
        return {str(code): desc for code, desc in (await self.db.execute(stmt)).all()}

    async def message(self, message_id: uuid.UUID) -> MessageFacts | None:
        m = (
            await self.db.execute(select(Message).where(Message.id == message_id))
        ).scalar_one_or_none()
        if m is None:
            return None
        return MessageFacts(
            m.id,
            m.thread_id,
            m.channel,
            m.subject,
            m.preview,
            m.body_text_key,
            m.from_name,
            m.from_address,
            m.sent_at or m.created_at,
        )

    async def document(self, document_id: uuid.UUID) -> DocumentFacts | None:
        d = await self.db.get(Document, document_id)
        if d is None:
            return None
        return DocumentFacts(d.id, d.render_status, d.original_filename)

    async def page_words(self, document_id: uuid.UUID) -> builtins.list[tuple[int, Any]]:
        stmt = (
            select(DocumentPage.page_number, DocumentPage.words)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return [(row[0], row[1]) for row in (await self.db.execute(stmt)).all()]

    async def pages(self, document_id: uuid.UUID) -> builtins.list[tuple[int, Any, str]]:
        """Each page's number, saved words and page-image key, in page order (#604)."""
        stmt = (
            select(DocumentPage.page_number, DocumentPage.words, DocumentPage.image_key)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return [(row[0], row[1], row[2]) for row in (await self.db.execute(stmt)).all()]

    async def requirement(self, requirement_id: uuid.UUID) -> RequirementFacts | None:
        req = await self.db.get(Requirement, requirement_id)
        if req is None:
            return None
        stmt = (
            select(RequirementLine)
            .where(RequirementLine.requirement_id == req.id)
            .order_by(RequirementLine.line_no)
        )
        lines = []
        for ln in (await self.db.execute(stmt)).scalars():
            bits = [ln.description, ln.grade or "", ln.specs or "", ln.packing or ""]
            if ln.quantity is not None and ln.unit:
                bits.append(f"{ln.quantity} {ln.unit}")
            lines.append(" ".join(b for b in bits if b))
        return RequirementFacts(
            req.id, req.ref, req.customer_id, req.source_message_id, req.notes, tuple(lines)
        )

    async def party_name(self, party_id: uuid.UUID) -> str | None:
        p = await self.db.get(Party, party_id)
        return None if p is None else (p.display_name or p.legal_name)

    async def quotation(self, quotation_id: uuid.UUID) -> OrderFacts | None:
        q = await self.db.get(Quotation, quotation_id)
        if q is None:
            return None
        stmt = (
            select(QuotationLine)
            .where(QuotationLine.quotation_id == q.id)
            .order_by(QuotationLine.line_no)
        )
        lines = tuple(
            OrderLineFacts(ln.product_id, ln.unit, ln.unit_price, None, None)
            for ln in (await self.db.execute(stmt)).scalars()
        )
        return OrderFacts(
            q.id, q.ref, q.customer_id, q.currency, q.incoterm, q.incoterm_place, q.payment_terms,
            lines,
        )  # fmt: skip

    async def sales_order(self, order_id: uuid.UUID) -> OrderFacts | None:
        so = await self.db.get(SalesOrder, order_id)
        if so is None:
            return None
        stmt = (
            select(SalesOrderLine)
            .where(SalesOrderLine.sales_order_id == so.id)
            .order_by(SalesOrderLine.line_no)
        )
        lines = tuple(
            OrderLineFacts(ln.product_id, ln.unit, ln.unit_price, ln.unit_cost, ln.supplier_id)
            for ln in (await self.db.execute(stmt)).scalars()
        )
        return OrderFacts(
            so.id, so.ref, so.customer_id, so.currency, so.incoterm, so.incoterm_place,
            so.payment_terms, lines,
        )  # fmt: skip

    async def invoice(self, invoice_id: uuid.UUID) -> InvoiceFacts | None:
        inv = await self.db.get(Invoice, invoice_id)
        if inv is None:
            return None
        return InvoiceFacts(inv.id, inv.ref, inv.currency, inv.status, inv.outstanding_amount)

    async def _port(self, unlocode: str | None) -> PortFacts | None:
        if not unlocode:
            return None
        stmt = select(Port.unlocode, Port.name, Port.time_zone).where(Port.unlocode == unlocode)
        row = (await self.db.execute(stmt)).first()
        return None if row is None else PortFacts(str(row[0]), row[1], row[2])

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        sh = await self.db.get(Shipment, shipment_id)
        if sh is None:
            return None
        stmt = (
            select(ShipmentLine, Product.name, Product.sku)
            .outerjoin(Product, Product.id == ShipmentLine.product_id)
            .where(ShipmentLine.shipment_id == sh.id)
            .order_by(ShipmentLine.line_no)
        )
        lines = tuple(
            ShipmentLineFacts(ln.id, ln.line_no, ln.description, name, sku)
            for ln, name, sku in (await self.db.execute(stmt)).all()
        )
        booking = (
            await self.db.execute(
                select(Booking).where(Booking.shipment_id == sh.id, Booking.is_current.is_(True))
            )
        ).scalar_one_or_none()
        return ShipmentFacts(
            sh.id,
            sh.ref,
            await self._port(sh.pol),
            await self._port(sh.pod),
            lines,
            booking.id if booking else None,
            booking.carrier_id if booking else None,
            booking.forwarder_id if booking else None,
        )

    # --- #878 cost_sheet / counter_offer lines and the credit note from a receipt

    async def quotation_lines(self, quotation_id: uuid.UUID) -> builtins.list[QuotationLineFacts]:
        """The quotation's lines with their ids, in line order."""
        stmt = (
            select(QuotationLine)
            .where(QuotationLine.quotation_id == quotation_id)
            .order_by(QuotationLine.line_no)
        )
        return [
            QuotationLineFacts(ln.id, ln.line_no, ln.product_id, ln.description, ln.unit)
            for ln in (await self.db.execute(stmt)).scalars()
        ]

    async def receipt_invoices(self, payment_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """The distinct invoices the receipt's live allocations settle (reversed ones don't)."""
        stmt = (
            select(PaymentAllocation.invoice_id)
            .where(
                PaymentAllocation.payment_id == payment_id,
                PaymentAllocation.reversed_at.is_(None),
                PaymentAllocation.invoice_id.is_not(None),
            )
            .distinct()
            .order_by(PaymentAllocation.invoice_id)
        )
        return list((await self.db.execute(stmt)).scalars())
