"""Which live records depend on a record about to be archived (ADR 0074).

A record is archived, never deleted; archiving is refused (409) while open work still points at
it: a customer with an open order, a product on an open quotation. Finished or cancelled work
does not block (it keeps its link; the archived record stays readable from it).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.buying_constants import LotStatus
from app.core.order_constants import (
    PurchaseOrderStatus,
    QuotationStatus,
    RequirementStatus,
    SalesOrderStatus,
)
from app.core.payment_constants import OPEN_INVOICE_STATUSES
from app.core.shipment_constants import TERMINAL_STATUSES
from app.core.subjects import SubjectType
from app.models.buying import Lot
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    QuotationLine,
    Requirement,
    SalesOrder,
    SalesOrderLine,
)
from app.models.payments import Invoice
from app.models.shipment import Shipment, ShipmentLine

# How many references to name per kind in the 409 (the count is always exact).
SAMPLE = 5

_OPEN_REQUIREMENT = [
    s.value
    for s in RequirementStatus
    if s not in (RequirementStatus.LOST, RequirementStatus.CANCELLED)
]
_OPEN_QUOTATION = [QuotationStatus.DRAFT.value, QuotationStatus.SENT.value]
_OPEN_SALES_ORDER = [
    s.value
    for s in SalesOrderStatus
    if s not in (SalesOrderStatus.CLOSED, SalesOrderStatus.CANCELLED)
]
_OPEN_PURCHASE_ORDER = [
    s.value
    for s in PurchaseOrderStatus
    if s not in (PurchaseOrderStatus.CLOSED, PurchaseOrderStatus.CANCELLED)
]
_OPEN_INVOICE = [s.value for s in OPEN_INVOICE_STATUSES]
_LIVE_SHIPMENT = [
    Shipment.archived_at.is_(None),
    Shipment.status.not_in([s.value for s in TERMINAL_STATUSES]),
]


@dataclass(frozen=True)
class Dependents:
    subject_type: SubjectType
    count: int
    refs: list[str]


class DependentsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _count(
        self,
        subject_type: SubjectType,
        ref: Any,
        id_column: Any,
        joins: Sequence[tuple[Any, ColumnElement[bool]]],
        where: Sequence[ColumnElement[bool]],
    ) -> Dependents | None:
        base = select(id_column.label("id"), ref.label("ref"))
        for target, on in joins:
            base = base.join(target, on)
        inner = base.where(*where).distinct().subquery()
        count = int((await self.db.execute(select(func.count()).select_from(inner))).scalar_one())
        if count == 0:
            return None
        refs = select(inner.c.ref).order_by(inner.c.ref).limit(SAMPLE)
        return Dependents(
            subject_type, count, [str(r) for r in (await self.db.execute(refs)).scalars()]
        )

    async def of_party(self, party_id: uuid.UUID) -> list[Dependents]:
        checks: list[tuple[Any, ...]] = [
            (
                SubjectType.SHIPMENT,
                Shipment.ref,
                Shipment.id,
                [],
                [
                    or_(
                        Shipment.customer_id == party_id,
                        Shipment.shipper_id == party_id,
                        Shipment.consignee_id == party_id,
                        Shipment.notify_party_id == party_id,
                        # The parties block (ADR 0090): our forwarder and customs broker.
                        Shipment.forwarder_id == party_id,
                        Shipment.cha_id == party_id,
                    ),
                    *_LIVE_SHIPMENT,
                ],
            ),
            (
                SubjectType.REQUIREMENT,
                Requirement.ref,
                Requirement.id,
                [],
                [
                    Requirement.customer_id == party_id,
                    Requirement.status.in_(_OPEN_REQUIREMENT),
                    Requirement.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.QUOTATION,
                Quotation.ref,
                Quotation.id,
                [],
                [
                    Quotation.customer_id == party_id,
                    Quotation.status.in_(_OPEN_QUOTATION),
                    Quotation.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.SALES_ORDER,
                SalesOrder.ref,
                SalesOrder.id,
                [],
                [
                    SalesOrder.customer_id == party_id,
                    SalesOrder.status.in_(_OPEN_SALES_ORDER),
                    SalesOrder.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.PURCHASE_ORDER,
                PurchaseOrder.ref,
                PurchaseOrder.id,
                [],
                [
                    PurchaseOrder.supplier_id == party_id,
                    PurchaseOrder.status.in_(_OPEN_PURCHASE_ORDER),
                    PurchaseOrder.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.INVOICE,
                Invoice.ref,
                Invoice.id,
                [],
                [Invoice.customer_id == party_id, Invoice.status.in_(_OPEN_INVOICE)],
            ),
        ]
        return await self._all(checks)

    async def of_product(self, product_id: uuid.UUID) -> list[Dependents]:
        checks: list[tuple[Any, ...]] = [
            (
                SubjectType.QUOTATION,
                Quotation.ref,
                Quotation.id,
                [(QuotationLine, QuotationLine.quotation_id == Quotation.id)],
                [
                    QuotationLine.product_id == product_id,
                    Quotation.status.in_(_OPEN_QUOTATION),
                    Quotation.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.SALES_ORDER,
                SalesOrder.ref,
                SalesOrder.id,
                [(SalesOrderLine, SalesOrderLine.sales_order_id == SalesOrder.id)],
                [
                    SalesOrderLine.product_id == product_id,
                    SalesOrder.status.in_(_OPEN_SALES_ORDER),
                    SalesOrder.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.PURCHASE_ORDER,
                PurchaseOrder.ref,
                PurchaseOrder.id,
                [(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)],
                [
                    PurchaseOrderLine.product_id == product_id,
                    PurchaseOrder.status.in_(_OPEN_PURCHASE_ORDER),
                    PurchaseOrder.archived_at.is_(None),
                ],
            ),
            (
                SubjectType.SHIPMENT,
                Shipment.ref,
                Shipment.id,
                [(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)],
                [ShipmentLine.product_id == product_id, *_LIVE_SHIPMENT],
            ),
            # Stock on hand (ADR 0140): issue or write it off first.
            (
                SubjectType.LOT,
                Lot.ref,
                Lot.id,
                [],
                [
                    Lot.product_id == product_id,
                    Lot.on_hand_qty > 0,
                    Lot.status != LotStatus.REVERSED.value,
                ],
            ),
        ]
        return await self._all(checks)

    async def _all(self, checks: list[tuple[Any, ...]]) -> list[Dependents]:
        out: list[Dependents] = []
        for subject_type, ref, id_column, joins, where in checks:
            found = await self._count(subject_type, ref, id_column, joins, where)
            if found is not None:
                out.append(found)
        return out
