"""Read queries behind `GET /shipments/{id}/costs` (ADR 0371): one query per source, however many
bills the shipment has. Tenant-scoped through RLS; entity scope applies to the shipment and the
bills through the session filter, but the quantity shares that apportion an order's costs count
every live shipment of the order (a share must not depend on who is looking)."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.buying_constants import VendorBillKind, VendorBillStatus
from app.core.shipment_constants import ShipmentStatus
from app.models.buying import VendorBill, VendorBillAllocation, VendorBillLine
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    SalesOrder,
    SalesOrderLine,
)
from app.models.party import Party
from app.models.payments import FxRateRecord
from app.models.sales import QuotationCostSheet
from app.models.shipment import Shipment, ShipmentLine
from app.models.tenant import Tenant

# Bills whose cost counts (ADR 0371 §3): approved and later; never drafts or cancelled bills.
COUNTED_BILL_STATUSES = (
    VendorBillStatus.APPROVED.value,
    VendorBillStatus.PARTIALLY_PAID.value,
    VendorBillStatus.PAID.value,
)


@dataclass(frozen=True)
class ShipmentFacts:
    id: uuid.UUID
    sales_order_id: uuid.UUID | None
    value_currency: str | None


@dataclass(frozen=True)
class OrderLineFacts:
    id: uuid.UUID
    quantity: Decimal
    weight: Decimal  # the line's amount (its share of the order's value); 0 when unpriced


@dataclass(frozen=True)
class ShippedQty:
    shipment_id: uuid.UUID
    sales_order_line_id: uuid.UUID
    quantity: Decimal


@dataclass(frozen=True)
class SheetFacts:
    currency: str
    result: dict[str, Any]
    quotation_ref: str


@dataclass(frozen=True)
class BilledService:
    """One live allocation of a service-bill line to the shipment or to its order."""

    bill_id: uuid.UUID
    bill_ref: str
    bill_date: date
    currency: str
    supplier: str
    line_id: uuid.UUID
    line_no: int
    description: str
    cost_category: str
    amount: Decimal
    to_order: bool


@dataclass(frozen=True)
class BilledGoods:
    """A goods-bill line on a purchase-order line that serves one of the order's lines."""

    bill_id: uuid.UUID
    bill_ref: str
    bill_date: date
    currency: str
    supplier: str
    line_id: uuid.UUID
    line_no: int
    po_ref: str
    sales_order_line_id: uuid.UUID
    amount: Decimal


@dataclass(frozen=True)
class RateRow:
    base: str
    quote: str
    rate_date: date
    rate: Decimal
    id: uuid.UUID


class ShipmentCostsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def base_currency(self, tenant_id: uuid.UUID) -> str | None:
        stmt = select(Tenant.base_currency).where(Tenant.id == tenant_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def shipment(self, shipment_id: uuid.UUID) -> ShipmentFacts | None:
        """The live shipment (archived ones are not found); entity scope applies."""
        stmt = select(Shipment.id, Shipment.sales_order_id, Shipment.value_currency).where(
            Shipment.id == shipment_id, Shipment.archived_at.is_(None)
        )
        row = (await self.db.execute(stmt)).first()
        return ShipmentFacts(row[0], row[1], row[2]) if row else None

    async def order_lines(self, sales_order_id: uuid.UUID) -> builtins.list[OrderLineFacts]:
        stmt = (
            select(SalesOrderLine.id, SalesOrderLine.quantity, SalesOrderLine.line_amount)
            .where(SalesOrderLine.sales_order_id == sales_order_id)
            .order_by(SalesOrderLine.line_no)
        )
        return [
            OrderLineFacts(r[0], Decimal(r[1]), Decimal(r[2] or 0))
            for r in (await self.db.execute(stmt)).all()
        ]

    async def shipped(self, sales_order_id: uuid.UUID) -> builtins.list[ShippedQty]:
        """What every live (not archived, not cancelled) shipment of the order carries of each
        order line: the weights that split an order's costs between its shipments."""
        stmt = (
            select(Shipment.id, ShipmentLine.sales_order_line_id, ShipmentLine.quantity)
            .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
            .where(
                Shipment.sales_order_id == sales_order_id,
                Shipment.archived_at.is_(None),
                Shipment.status != ShipmentStatus.CANCELLED.value,
                ShipmentLine.sales_order_line_id.is_not(None),
            )
            .execution_options(entity_scope=False)
        )
        return [
            ShippedQty(r[0], r[1], Decimal(r[2]))
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None
        ]

    async def live_shipments(self, sales_order_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """Every live shipment of the order, linked lines or not (the fallback split)."""
        stmt = (
            select(Shipment.id)
            .where(
                Shipment.sales_order_id == sales_order_id,
                Shipment.archived_at.is_(None),
                Shipment.status != ShipmentStatus.CANCELLED.value,
            )
            .execution_options(entity_scope=False)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def cost_sheet(self, sales_order_id: uuid.UUID) -> SheetFacts | None:
        """The cost sheet of the quotation the order was converted from, if it has one."""
        stmt = (
            select(QuotationCostSheet.currency, QuotationCostSheet.result, Quotation.ref)
            .join(Quotation, Quotation.id == QuotationCostSheet.quotation_id)
            .join(SalesOrder, SalesOrder.quotation_id == Quotation.id)
            .where(SalesOrder.id == sales_order_id)
        )
        row = (await self.db.execute(stmt)).first()
        return SheetFacts(row[0], dict(row[1] or {}), row[2]) if row else None

    async def billed_services(
        self, shipment_id: uuid.UUID, sales_order_id: uuid.UUID | None
    ) -> builtins.list[BilledService]:
        """Live allocations to the shipment, or to its order, of counted service bills."""
        target = VendorBillAllocation.shipment_id == shipment_id
        if sales_order_id is not None:
            target = or_(target, VendorBillAllocation.sales_order_id == sales_order_id)
        stmt = (
            select(
                VendorBill.id,
                VendorBill.ref,
                VendorBill.bill_date,
                VendorBill.currency,
                Party.legal_name,
                VendorBillLine.id,
                VendorBillLine.line_no,
                VendorBillLine.description,
                VendorBillLine.cost_category,
                VendorBillAllocation.amount,
                VendorBillAllocation.sales_order_id,
            )
            .join(VendorBill, VendorBill.id == VendorBillAllocation.vendor_bill_id)
            .join(VendorBillLine, VendorBillLine.id == VendorBillAllocation.vendor_bill_line_id)
            .join(Party, Party.id == VendorBill.supplier_id)
            .where(
                VendorBillAllocation.archived_at.is_(None),
                VendorBill.kind == VendorBillKind.SERVICE.value,
                VendorBill.status.in_(COUNTED_BILL_STATUSES),
                VendorBill.archived_at.is_(None),
                target,
            )
            .order_by(VendorBill.bill_date, VendorBill.ref, VendorBillLine.line_no)
        )
        return [
            BilledService(
                bill_id=r[0],
                bill_ref=r[1],
                bill_date=r[2],
                currency=r[3],
                supplier=r[4],
                line_id=r[5],
                line_no=r[6],
                description=r[7],
                cost_category=r[8] or "other",
                amount=Decimal(r[9]),
                to_order=r[10] is not None,
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def billed_goods(
        self, order_line_ids: Collection[uuid.UUID]
    ) -> builtins.list[BilledGoods]:
        """Lines of counted goods bills whose purchase-order line serves one of the order lines."""
        if not order_line_ids:
            return []
        stmt = (
            select(
                VendorBill.id,
                VendorBill.ref,
                VendorBill.bill_date,
                VendorBill.currency,
                Party.legal_name,
                VendorBillLine.id,
                VendorBillLine.line_no,
                PurchaseOrder.ref,
                PurchaseOrderLine.sales_order_line_id,
                VendorBillLine.line_amount,
            )
            .join(VendorBill, VendorBill.id == VendorBillLine.vendor_bill_id)
            .join(PurchaseOrderLine, PurchaseOrderLine.id == VendorBillLine.purchase_order_line_id)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .join(Party, Party.id == VendorBill.supplier_id)
            .where(
                PurchaseOrderLine.sales_order_line_id.in_(set(order_line_ids)),
                VendorBill.kind == VendorBillKind.GOODS.value,
                VendorBill.status.in_(COUNTED_BILL_STATUSES),
                VendorBill.archived_at.is_(None),
            )
            .order_by(VendorBill.bill_date, VendorBill.ref, VendorBillLine.line_no)
        )
        return [
            BilledGoods(
                bill_id=r[0],
                bill_ref=r[1],
                bill_date=r[2],
                currency=r[3],
                supplier=r[4],
                line_id=r[5],
                line_no=r[6],
                po_ref=r[7],
                sales_order_line_id=r[8],
                amount=Decimal(r[9]),
            )
            for r in (await self.db.execute(stmt)).all()
            if r[8] is not None
        ]

    async def rates(
        self, currencies: Collection[str], *, start: date, end: date
    ) -> builtins.list[RateRow]:
        """Live rates between any two of `currencies` recorded from `start` to `end`."""
        if not currencies:
            return []
        stmt = select(
            FxRateRecord.base,
            FxRateRecord.quote,
            FxRateRecord.rate_date,
            FxRateRecord.rate,
            FxRateRecord.id,
        ).where(
            FxRateRecord.base.in_(set(currencies)),
            FxRateRecord.quote.in_(set(currencies)),
            FxRateRecord.rate_date >= start,
            FxRateRecord.rate_date <= end,
            FxRateRecord.archived_at.is_(None),
        )
        return [
            RateRow(r[0], r[1], r[2], Decimal(r[3]), r[4])
            for r in (await self.db.execute(stmt)).all()
        ]
