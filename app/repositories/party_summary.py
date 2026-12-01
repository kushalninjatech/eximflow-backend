"""Counts and totals about one party across modules (PTY-03a overview; ADR 0078).

One aggregate query per module, never a row per record: open quotations and orders, shipments
by status and phase, receivables per currency, and the last message exchanged.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.order_constants import PurchaseOrderStatus, QuotationStatus, SalesOrderStatus
from app.core.payment_constants import OPEN_INVOICE_STATUSES
from app.core.shipment_constants import ACTIVE_STATUSES, ShipmentPhase
from app.models.message import MessageThread
from app.models.orders import PurchaseOrder, Quotation, SalesOrder
from app.models.payments import Invoice
from app.models.shipment import Shipment

OPEN_QUOTATIONS = (QuotationStatus.DRAFT.value, QuotationStatus.SENT.value)
CLOSED_SALES_ORDERS = (SalesOrderStatus.CLOSED.value, SalesOrderStatus.CANCELLED.value)
CLOSED_PURCHASE_ORDERS = (PurchaseOrderStatus.CLOSED.value, PurchaseOrderStatus.CANCELLED.value)
# Status tracks (ADR 0071): open or on hold is active; sailed and not yet arrived is in transit.
ACTIVE_SHIPMENTS = tuple(s.value for s in ACTIVE_STATUSES)
IN_TRANSIT = (ShipmentPhase.IN_TRANSIT.value,)


@dataclass
class MoneyByCurrency:
    currency: str
    count: int
    amount: Decimal
    overdue_amount: Decimal = Decimal(0)


@dataclass
class PartyFigures:
    open_quotations: int = 0
    open_sales_orders: int = 0
    open_sales_order_value: list[MoneyByCurrency] = field(default_factory=list)
    open_purchase_orders: int = 0
    active_shipments: int = 0
    shipments_in_transit: int = 0
    receivables: list[MoneyByCurrency] = field(default_factory=list)
    open_invoices: int = 0
    overdue_invoices: int = 0
    last_contact_at: datetime | None = None


class PartySummaryRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def figures(self, party_id: uuid.UUID, *, today: date) -> PartyFigures:
        out = PartyFigures()
        out.open_quotations = int(
            (
                await self.db.execute(
                    select(func.count(Quotation.id)).where(
                        Quotation.customer_id == party_id,
                        Quotation.status.in_(OPEN_QUOTATIONS),
                        Quotation.archived_at.is_(None),
                    )
                )
            ).scalar_one()
        )
        so_rows = (
            await self.db.execute(
                select(
                    SalesOrder.currency,
                    func.count(SalesOrder.id),
                    func.sum(SalesOrder.total_amount),
                )
                .where(
                    SalesOrder.customer_id == party_id,
                    SalesOrder.status.not_in(CLOSED_SALES_ORDERS),
                    SalesOrder.archived_at.is_(None),
                )
                .group_by(SalesOrder.currency)
                .order_by(SalesOrder.currency)
            )
        ).all()
        for currency, count, amount in so_rows:
            out.open_sales_orders += int(count)
            out.open_sales_order_value.append(
                MoneyByCurrency(currency, int(count), amount or Decimal(0))
            )
        out.open_purchase_orders = int(
            (
                await self.db.execute(
                    select(func.count(PurchaseOrder.id)).where(
                        PurchaseOrder.supplier_id == party_id,
                        PurchaseOrder.status.not_in(CLOSED_PURCHASE_ORDERS),
                        PurchaseOrder.archived_at.is_(None),
                    )
                )
            ).scalar_one()
        )
        active, transit = (
            await self.db.execute(
                select(
                    func.count(Shipment.id),
                    func.count(Shipment.id).filter(Shipment.phase.in_(IN_TRANSIT)),
                ).where(
                    Shipment.customer_id == party_id,
                    Shipment.archived_at.is_(None),
                    Shipment.status.in_(ACTIVE_SHIPMENTS),
                )
            )
        ).one()
        out.active_shipments, out.shipments_in_transit = int(active), int(transit)
        overdue = Invoice.due_date < today
        inv_rows = (
            await self.db.execute(
                select(
                    Invoice.currency,
                    func.count(Invoice.id),
                    func.sum(Invoice.outstanding_amount),
                    func.sum(case((overdue, Invoice.outstanding_amount), else_=Decimal(0))),
                    func.count(Invoice.id).filter(overdue),
                )
                .where(
                    Invoice.customer_id == party_id,
                    Invoice.status.in_([s.value for s in OPEN_INVOICE_STATUSES]),
                )
                .group_by(Invoice.currency)
                .order_by(Invoice.currency)
            )
        ).all()
        for currency, count, amount, overdue_amount, overdue_count in inv_rows:
            out.open_invoices += int(count)
            out.overdue_invoices += int(overdue_count)
            out.receivables.append(
                MoneyByCurrency(
                    currency, int(count), amount or Decimal(0), overdue_amount or Decimal(0)
                )
            )
        out.last_contact_at = (
            await self.db.execute(
                select(func.max(MessageThread.last_message_at)).where(
                    MessageThread.party_id == party_id
                )
            )
        ).scalar_one()
        return out
