"""Read queries behind the margin of a shipment and of a sales order (ADR 0371 "Profit"): what was
shipped at what price, the invoices with their notes, the receipts' bank charges with the
allocations that share them, and the incentive claims. Tenant-scoped through RLS; entity scope
applies to the shipment, order, invoices and claims through the session filter."""

from __future__ import annotations

import builtins
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.payment_constants import ISSUED_INVOICE_STATUSES, InvoiceKind
from app.core.shipment_constants import ShipmentStatus
from app.models.orders import SalesOrder, SalesOrderLine
from app.models.payments import IncentiveClaim, Invoice, PaymentAllocation, PaymentReceived
from app.models.shipment import Shipment, ShipmentLine

_ISSUED = tuple(s.value for s in ISSUED_INVOICE_STATUSES)


@dataclass(frozen=True)
class ShipmentFacts:
    id: uuid.UUID
    sales_order_id: uuid.UUID | None
    status: str
    money_state: str
    trade_direction: str
    realisation_required: bool


@dataclass(frozen=True)
class OrderFacts:
    id: uuid.UUID
    currency: str


@dataclass(frozen=True)
class ShippedPrice:
    """What a shipment carries of one order line, with the line's net total and ordered quantity."""

    sales_order_line_id: uuid.UUID
    shipped: Decimal
    ordered: Decimal
    line_total: Decimal | None


@dataclass(frozen=True)
class InvoiceFacts:
    id: uuid.UUID
    currency: str
    issue_date: date
    total: Decimal
    credited: Decimal
    debited: Decimal
    outstanding: Decimal
    booked_rate: Decimal | None
    booked_base: str | None


@dataclass(frozen=True)
class ReceiptShare:
    """One live allocation of a receipt that has bank charges. `amount` is in the receipt's
    currency; the receipt's charges are split between all its allocations by it."""

    payment_id: uuid.UUID
    allocation_id: uuid.UUID
    invoice_id: uuid.UUID
    amount: Decimal
    currency: str
    value_date: date
    bank_charges: Decimal


@dataclass(frozen=True)
class ClaimFacts:
    status: str
    currency: str | None
    received_amount: Decimal | None


class MarginRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        """The live shipment (archived ones are not found); entity scope applies."""
        stmt = select(
            Shipment.id,
            Shipment.sales_order_id,
            Shipment.status,
            Shipment.money_state,
            Shipment.trade_direction,
            Shipment.realisation_required,
        ).where(Shipment.id == shipment_id, Shipment.archived_at.is_(None))
        row = (await self.db.execute(stmt)).first()
        return None if row is None else ShipmentFacts(*row)

    async def order(self, order_id: uuid.UUID) -> OrderFacts | None:
        stmt = select(SalesOrder.id, SalesOrder.currency).where(
            SalesOrder.id == order_id, SalesOrder.archived_at.is_(None)
        )
        row = (await self.db.execute(stmt)).first()
        return None if row is None else OrderFacts(row[0], row[1])

    async def live_shipment_facts(self, order_id: uuid.UUID) -> builtins.list[ShipmentFacts]:
        """The order's shipments the caller can see that are not archived or cancelled, in one
        query (the facts the margin needs, so none is read again)."""
        stmt = (
            select(
                Shipment.id,
                Shipment.sales_order_id,
                Shipment.status,
                Shipment.money_state,
                Shipment.trade_direction,
                Shipment.realisation_required,
            )
            .where(
                Shipment.sales_order_id == order_id,
                Shipment.archived_at.is_(None),
                Shipment.status != ShipmentStatus.CANCELLED.value,
            )
            .order_by(Shipment.created_at, Shipment.id)
        )
        return [ShipmentFacts(*r) for r in (await self.db.execute(stmt)).all()]

    async def has_live_shipments(self, order_id: uuid.UUID) -> bool:
        """Whether any live shipment exists, whoever the caller is (an order-level cost is split
        between all of them, so an entity-scoped caller must not see it as unapportioned)."""
        stmt = (
            select(func.count())
            .select_from(Shipment)
            .where(
                Shipment.sales_order_id == order_id,
                Shipment.archived_at.is_(None),
                Shipment.status != ShipmentStatus.CANCELLED.value,
            )
            .execution_options(entity_scope=False)
        )
        return bool((await self.db.execute(stmt)).scalar_one())

    async def shipped_prices(self, shipment_id: uuid.UUID) -> builtins.list[ShippedPrice]:
        """Per order line, the quantity this shipment carries, with the line's net total and
        ordered quantity (the price of one unit is total / ordered)."""
        stmt = (
            select(
                ShipmentLine.sales_order_line_id,
                func.sum(ShipmentLine.quantity),
                SalesOrderLine.quantity,
                SalesOrderLine.line_total,
            )
            .join(SalesOrderLine, SalesOrderLine.id == ShipmentLine.sales_order_line_id)
            .where(ShipmentLine.shipment_id == shipment_id)
            .group_by(
                ShipmentLine.sales_order_line_id,
                SalesOrderLine.quantity,
                SalesOrderLine.line_total,
                SalesOrderLine.line_no,
            )
            .order_by(SalesOrderLine.line_no)
        )
        return [
            ShippedPrice(
                r[0], Decimal(r[1]), Decimal(r[2]), None if r[3] is None else Decimal(r[3])
            )
            for r in (await self.db.execute(stmt)).all()
            if r[0] is not None
        ]

    async def invoices(
        self, *, shipment_id: uuid.UUID | None = None, unshipped_of_order: uuid.UUID | None = None
    ) -> builtins.list[InvoiceFacts]:
        """Issued, not cancelled commercial invoices of a shipment, or of an order but of no
        shipment. Proforma invoices and drafts never count."""
        stmt = select(
            Invoice.id,
            Invoice.currency,
            Invoice.issue_date,
            Invoice.total_amount,
            Invoice.credited_amount,
            Invoice.debited_amount,
            Invoice.outstanding_amount,
            Invoice.booked_fx_rate,
            Invoice.booked_base_currency,
        ).where(Invoice.kind == InvoiceKind.COMMERCIAL.value, Invoice.status.in_(_ISSUED))
        if shipment_id is not None:
            stmt = stmt.where(Invoice.shipment_id == shipment_id)
        else:
            stmt = stmt.where(
                Invoice.sales_order_id == unshipped_of_order, Invoice.shipment_id.is_(None)
            )
        stmt = stmt.order_by(Invoice.issue_date, Invoice.id)
        return [
            InvoiceFacts(
                id=r[0],
                currency=r[1],
                issue_date=r[2],
                total=Decimal(r[3]),
                credited=Decimal(r[4]),
                debited=Decimal(r[5]),
                outstanding=Decimal(r[6]),
                booked_rate=None if r[7] is None else Decimal(r[7]),
                booked_base=r[8],
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def receipt_shares(
        self, invoice_ids: builtins.list[uuid.UUID]
    ) -> builtins.list[ReceiptShare]:
        """Every live allocation (not an advance application) of each receipt that has bank
        charges and an allocation to one of `invoice_ids`: the weights its charges are split by."""
        if not invoice_ids:
            return []
        ours = (
            select(PaymentAllocation.payment_id)
            .where(
                PaymentAllocation.invoice_id.in_(invoice_ids),
                PaymentAllocation.reversed_at.is_(None),
                PaymentAllocation.advance_id.is_(None),
            )
            .scalar_subquery()
        )
        stmt = (
            select(
                PaymentAllocation.payment_id,
                PaymentAllocation.id,
                PaymentAllocation.invoice_id,
                PaymentAllocation.amount,
                PaymentReceived.currency,
                PaymentReceived.value_date,
                PaymentReceived.bank_charges,
            )
            .join(PaymentReceived, PaymentReceived.id == PaymentAllocation.payment_id)
            .where(
                PaymentAllocation.payment_id.in_(ours),
                PaymentAllocation.reversed_at.is_(None),
                PaymentAllocation.advance_id.is_(None),
                PaymentReceived.bank_charges > 0,
            )
            .order_by(PaymentAllocation.payment_id, PaymentAllocation.id)
            .execution_options(entity_scope=False)
        )
        return [
            ReceiptShare(r[0], r[1], r[2], Decimal(r[3]), r[4], r[5], Decimal(r[6] or 0))
            for r in (await self.db.execute(stmt)).all()
        ]

    async def claims(self, shipment_id: uuid.UUID) -> builtins.list[ClaimFacts]:
        stmt = (
            select(IncentiveClaim.status, IncentiveClaim.currency, IncentiveClaim.received_amount)
            .where(IncentiveClaim.shipment_id == shipment_id)
            .order_by(IncentiveClaim.programme_code)
        )
        return [
            ClaimFacts(r[0], r[1], None if r[2] is None else Decimal(r[2]))
            for r in (await self.db.execute(stmt)).all()
        ]
