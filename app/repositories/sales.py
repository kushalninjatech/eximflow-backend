"""Data access for the sales work of C1 (ADRs 0086-0089): cost sheets, buyer responses, order
versions and line cancellations, and the read-only queries behind the pipeline, fulfilment, an
order's required documents and the archive checks. Tenant-scoped by RLS.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.compose_constants import GeneratedStatus
from app.core.order_constants import (
    PurchaseOrderStatus,
    QuotationStatus,
    SalesOrderStatus,
)
from app.core.shipment_constants import ShipmentStatus
from app.core.subjects import SubjectType
from app.models.compose import GeneratedDocument
from app.models.document import Document
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    Requirement,
    RequirementLine,
    SalesOrder,
)
from app.models.payments import Invoice
from app.models.product import Product
from app.models.sales import (
    QuotationCostSheet,
    QuotationResponse,
    QuotationResponseLine,
    SalesOrderLineCancellation,
    SalesOrderVersion,
)
from app.models.shipment import Shipment, ShipmentLine
from app.repositories.archive import SAMPLE, Dependents
from app.repositories.base import BaseRepository
from app.repositories.company import ApprovalLimitSettingsRepository
from app.repositories.membership import MembershipRepository
from app.repositories.payments import FxRateRepository


class QuotationCostSheetRepository(BaseRepository[QuotationCostSheet]):
    model = QuotationCostSheet

    async def for_quotation(
        self, quotation_id: uuid.UUID, *, lock: bool = False
    ) -> QuotationCostSheet | None:
        stmt = select(QuotationCostSheet).where(QuotationCostSheet.quotation_id == quotation_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class QuotationResponseRepository(BaseRepository[QuotationResponse]):
    model = QuotationResponse

    async def for_quotation(self, quotation_id: uuid.UUID) -> builtins.list[QuotationResponse]:
        stmt = (
            select(QuotationResponse)
            .where(QuotationResponse.quotation_id == quotation_id)
            .order_by(QuotationResponse.received_at, QuotationResponse.id)
        )
        return list((await self.db.execute(stmt)).scalars())


class QuotationResponseLineRepository(BaseRepository[QuotationResponseLine]):
    model = QuotationResponseLine

    async def for_responses(
        self, response_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[QuotationResponseLine]]:
        out: dict[uuid.UUID, list[QuotationResponseLine]] = {rid: [] for rid in response_ids}
        if not response_ids:
            return out
        stmt = (
            select(QuotationResponseLine)
            .where(QuotationResponseLine.response_id.in_(list(response_ids)))
            .order_by(QuotationResponseLine.response_id, QuotationResponseLine.line_no)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.response_id].append(row)
        return out

    async def add_all(self, rows: Sequence[QuotationResponseLine]) -> None:
        self.db.add_all(rows)
        await self.db.flush()


class SalesOrderVersionRepository(BaseRepository[SalesOrderVersion]):
    model = SalesOrderVersion

    async def for_order(self, sales_order_id: uuid.UUID) -> builtins.list[SalesOrderVersion]:
        stmt = (
            select(SalesOrderVersion)
            .where(SalesOrderVersion.sales_order_id == sales_order_id)
            .order_by(SalesOrderVersion.version_no)
        )
        return list((await self.db.execute(stmt)).scalars())


class SalesOrderLineCancellationRepository(BaseRepository[SalesOrderLineCancellation]):
    model = SalesOrderLineCancellation

    async def for_order(
        self, sales_order_id: uuid.UUID
    ) -> builtins.list[SalesOrderLineCancellation]:
        stmt = (
            select(SalesOrderLineCancellation)
            .where(SalesOrderLineCancellation.sales_order_id == sales_order_id)
            .order_by(SalesOrderLineCancellation.created_at, SalesOrderLineCancellation.id)
        )
        return list((await self.db.execute(stmt)).scalars())


# ---------------------------------------------------------------- read-only queries


@dataclass(frozen=True)
class PipelineStat:
    status: str
    currency: str | None
    count: int
    amount: Decimal | None


@dataclass(frozen=True)
class ShipmentLineFact:
    sales_order_line_id: uuid.UUID
    shipment_id: uuid.UUID
    shipment_ref: str
    shipment_status: str
    ops_state: str
    quantity: Decimal
    unit: str


@dataclass(frozen=True)
class ProductFact:
    hs_code: str | None
    category: str | None
    is_dg: bool
    flags: tuple[str, ...]


@dataclass(frozen=True)
class DocumentFact:
    id: uuid.UUID
    document_type_code: str
    status: str
    shipment_id: uuid.UUID | None
    created_at: datetime


_LIVE_SHIPMENT: tuple[ColumnElement[bool], ...] = (
    Shipment.archived_at.is_(None),
    Shipment.status != ShipmentStatus.CANCELLED.value,
)


class SalesQueryRepository(BaseRepository[SalesOrder]):
    """Aggregates and cross-module reads the sales services need (no writes)."""

    model = SalesOrder

    # ------------------------------------------------------------ pipeline

    async def requirement_counts(
        self, customer_id: uuid.UUID | None, statuses: Sequence[str]
    ) -> builtins.list[PipelineStat]:
        where: list[ColumnElement[bool]] = [
            Requirement.archived_at.is_(None),
            Requirement.status.in_(list(statuses)),
        ]
        if customer_id is not None:
            where.append(Requirement.customer_id == customer_id)
        stmt = select(Requirement.status, func.count()).where(*where).group_by(Requirement.status)
        counts = {str(r[0]): int(r[1]) for r in (await self.db.execute(stmt)).all()}
        value = func.sum(RequirementLine.target_price * RequirementLine.quantity)
        vstmt = (
            select(Requirement.status, Requirement.currency, value)
            .join(RequirementLine, RequirementLine.requirement_id == Requirement.id)
            .where(
                *where,
                Requirement.currency.is_not(None),
                RequirementLine.target_price.is_not(None),
                RequirementLine.quantity.is_not(None),
            )
            .group_by(Requirement.status, Requirement.currency)
        )
        out = [PipelineStat(s, None, n, None) for s, n in counts.items()]
        out += [
            PipelineStat(str(r[0]), r[1], 0, r[2]) for r in (await self.db.execute(vstmt)).all()
        ]
        return out

    async def _priced_stats(
        self,
        model: type[Quotation] | type[SalesOrder],
        customer_id: uuid.UUID | None,
        statuses: Sequence[str],
    ) -> builtins.list[PipelineStat]:
        where: list[ColumnElement[bool]] = [
            model.archived_at.is_(None),
            model.status.in_(list(statuses)),
        ]
        if customer_id is not None:
            where.append(model.customer_id == customer_id)
        stmt = (
            select(model.status, model.currency, func.count(), func.sum(model.total_amount))
            .where(*where)
            .group_by(model.status, model.currency)
        )
        return [
            PipelineStat(str(r[0]), r[1], int(r[2]), r[3])
            for r in (await self.db.execute(stmt)).all()
        ]

    async def quotation_stats(
        self, customer_id: uuid.UUID | None, statuses: Sequence[str]
    ) -> builtins.list[PipelineStat]:
        live = [s for s in statuses if s != QuotationStatus.SUPERSEDED.value]
        return await self._priced_stats(Quotation, customer_id, live)

    async def sales_order_stats(
        self, customer_id: uuid.UUID | None, statuses: Sequence[str]
    ) -> builtins.list[PipelineStat]:
        return await self._priced_stats(SalesOrder, customer_id, statuses)

    # ------------------------------------------------------------ fulfilment

    async def shipment_lines(
        self, sales_order_line_ids: Sequence[uuid.UUID]
    ) -> builtins.list[ShipmentLineFact]:
        """Cargo lines of live (not cancelled, not archived) shipments for these order lines."""
        if not sales_order_line_ids:
            return []
        stmt = (
            select(
                ShipmentLine.sales_order_line_id,
                Shipment.id,
                Shipment.ref,
                Shipment.status,
                Shipment.ops_state,
                ShipmentLine.quantity,
                ShipmentLine.quantity_unit,
            )
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .where(
                ShipmentLine.sales_order_line_id.in_(list(sales_order_line_ids)), *_LIVE_SHIPMENT
            )
            .order_by(Shipment.created_at, Shipment.id, ShipmentLine.line_no)
        )
        return [
            ShipmentLineFact(r[0], r[1], r[2], r[3], r[4], r[5], r[6])
            for r in (await self.db.execute(stmt)).all()
            if r[0] is not None
        ]

    async def purchased(
        self, sales_order_line_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[tuple[Decimal, str]]]:
        """Quantities on live purchase orders, per order line and unit."""
        out: dict[uuid.UUID, list[tuple[Decimal, str]]] = {}
        if not sales_order_line_ids:
            return out
        stmt = (
            select(
                PurchaseOrderLine.sales_order_line_id,
                PurchaseOrderLine.unit,
                func.sum(PurchaseOrderLine.quantity),
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .where(
                PurchaseOrderLine.sales_order_line_id.in_(list(sales_order_line_ids)),
                PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
                PurchaseOrder.archived_at.is_(None),
            )
            .group_by(PurchaseOrderLine.sales_order_line_id, PurchaseOrderLine.unit)
        )
        for line_id, unit, qty in (await self.db.execute(stmt)).all():
            if line_id is not None:
                out.setdefault(line_id, []).append((qty, str(unit)))
        return out

    # ------------------------------------------------------------ requirements of an order

    async def product_facts(self, product_ids: Sequence[uuid.UUID]) -> builtins.list[ProductFact]:
        if not product_ids:
            return []
        stmt = select(Product.hs_code, Product.category, Product.is_dg, Product.attributes).where(
            Product.id.in_(list(set(product_ids)))
        )
        out: list[ProductFact] = []
        for hs, category, is_dg, attributes in (await self.db.execute(stmt)).all():
            flags = attributes.get("flags") if isinstance(attributes, dict) else None
            out.append(
                ProductFact(
                    hs_code=hs or None,
                    category=category,
                    is_dg=bool(is_dg),
                    flags=tuple(str(f) for f in flags) if isinstance(flags, list) else (),
                )
            )
        return out

    async def live_shipment_ids(self, sales_order_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        stmt = (
            select(Shipment.id)
            .where(Shipment.sales_order_id == sales_order_id, *_LIVE_SHIPMENT)
            .order_by(Shipment.created_at, Shipment.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def order_documents(
        self, sales_order_id: uuid.UUID, shipment_ids: Sequence[uuid.UUID]
    ) -> builtins.list[DocumentFact]:
        """Current documents of the order and of its live shipments."""
        subject = Document.sales_order_id == sales_order_id
        if shipment_ids:
            subject = subject | Document.shipment_id.in_(list(shipment_ids))
        stmt = (
            select(
                Document.id,
                Document.document_type_code,
                Document.status,
                Document.shipment_id,
                Document.created_at,
            )
            .where(subject, Document.is_current.is_(True))
            .order_by(Document.created_at, Document.id)
        )
        return [DocumentFact(*r) for r in (await self.db.execute(stmt)).all()]

    # ------------------------------------------------------------ generated documents

    async def latest_generated(
        self,
        document_type_code: str,
        *,
        sales_order_id: uuid.UUID | None = None,
        quotation_id: uuid.UUID | None = None,
        purchase_order_id: uuid.UUID | None = None,
    ) -> GeneratedDocument | None:
        """The newest generated version of a document of this type on the record (a superseded
        one only when nothing newer exists)."""
        stmt = select(GeneratedDocument).where(
            GeneratedDocument.document_type_code == document_type_code
        )
        if sales_order_id is not None:
            stmt = stmt.where(GeneratedDocument.sales_order_id == sales_order_id)
        if quotation_id is not None:
            stmt = stmt.where(GeneratedDocument.quotation_id == quotation_id)
        if purchase_order_id is not None:
            stmt = stmt.where(GeneratedDocument.purchase_order_id == purchase_order_id)
        stmt = stmt.order_by(
            (GeneratedDocument.status == GeneratedStatus.SUPERSEDED.value).asc(),
            GeneratedDocument.created_at.desc(),
            GeneratedDocument.id.desc(),
        ).limit(1)
        return (await self.db.execute(stmt)).scalars().first()

    async def document_versions(self, document_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not document_ids:
            return {}
        stmt = select(Document.id, Document.version).where(Document.id.in_(list(document_ids)))
        return {r[0]: int(r[1]) for r in (await self.db.execute(stmt)).all()}

    # ------------------------------------------------------------ archive checks (ADR 0089)

    async def _sample(
        self, subject_type: SubjectType, ref: Any, where: Sequence[ColumnElement[bool]]
    ) -> Dependents | None:
        inner = select(ref.label("ref")).where(*where).distinct().subquery()
        count = int((await self.db.execute(select(func.count()).select_from(inner))).scalar_one())
        if count == 0:
            return None
        refs = select(inner.c.ref).order_by(inner.c.ref).limit(SAMPLE)
        return Dependents(
            subject_type, count, [str(r) for r in (await self.db.execute(refs)).scalars()]
        )

    async def requirement_dependents(self, requirement_id: uuid.UUID) -> builtins.list[Dependents]:
        found = [
            await self._sample(
                SubjectType.QUOTATION,
                Quotation.ref,
                [Quotation.requirement_id == requirement_id, Quotation.archived_at.is_(None)],
            ),
            await self._sample(
                SubjectType.SALES_ORDER,
                SalesOrder.ref,
                [SalesOrder.requirement_id == requirement_id, SalesOrder.archived_at.is_(None)],
            ),
        ]
        return [d for d in found if d is not None]

    async def quotation_dependents(self, quotation_id: uuid.UUID) -> builtins.list[Dependents]:
        found = await self._sample(
            SubjectType.SALES_ORDER,
            SalesOrder.ref,
            [SalesOrder.quotation_id == quotation_id, SalesOrder.archived_at.is_(None)],
        )
        return [found] if found else []

    async def sales_order_dependents(self, sales_order_id: uuid.UUID) -> builtins.list[Dependents]:
        found = [
            await self._sample(
                SubjectType.PURCHASE_ORDER,
                PurchaseOrder.ref,
                [
                    PurchaseOrder.sales_order_id == sales_order_id,
                    PurchaseOrder.archived_at.is_(None),
                    PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
                ],
            ),
            await self._sample(
                SubjectType.SHIPMENT,
                Shipment.ref,
                [Shipment.sales_order_id == sales_order_id, *_LIVE_SHIPMENT],
            ),
            await self._sample(
                SubjectType.INVOICE, Invoice.ref, [Invoice.sales_order_id == sales_order_id]
            ),
        ]
        return [d for d in found if d is not None]

    async def open_sales_orders_from_quotation(self, quotation_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            SalesOrder.quotation_id == quotation_id,
            SalesOrder.archived_at.is_(None),
            SalesOrder.status != SalesOrderStatus.CANCELLED.value,
        )
        return int((await self.db.execute(stmt)).scalar_one())


@dataclass(frozen=True)
class SalesRepositories:
    """What the C1 sales services read and write beyond the four commercial documents."""

    queries: SalesQueryRepository
    cost_sheets: QuotationCostSheetRepository
    responses: QuotationResponseRepository
    response_lines: QuotationResponseLineRepository
    versions: SalesOrderVersionRepository
    cancellations: SalesOrderLineCancellationRepository
    fx_rates: FxRateRepository
    approval_limits: ApprovalLimitSettingsRepository
    memberships: MembershipRepository

    @classmethod
    def on(cls, db: AsyncSession) -> SalesRepositories:
        return cls(
            queries=SalesQueryRepository(db),
            cost_sheets=QuotationCostSheetRepository(db),
            responses=QuotationResponseRepository(db),
            response_lines=QuotationResponseLineRepository(db),
            versions=SalesOrderVersionRepository(db),
            cancellations=SalesOrderLineCancellationRepository(db),
            fx_rates=FxRateRepository(db),
            approval_limits=ApprovalLimitSettingsRepository(db),
            memberships=MembershipRepository(db),
        )
