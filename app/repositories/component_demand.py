"""Component demand data access (ADR 0731), tenant-scoped through RLS.

`component_demands`, `sales_orders`, `purchase_orders` and `lots` are entity-scoped: a member
limited to some entities sees only theirs in every SELECT here (ADR 0130 §3). The review-flag
updates run for whoever changed the BOM or the order and reach every entity on purpose
(`entity_scope=False`); explosion reads the confirmed order the same way.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, case, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.core.bom_constants import DemandReviewReason
from app.core.buying_constants import LotStatus
from app.core.exceptions import BadRequestError
from app.core.ids import new_id
from app.core.order_constants import PurchaseOrderStatus, SalesOrderStatus
from app.core.pagination import clamp_limit, decode_cursor, encode_cursor
from app.db.entities import ENTITY_SCOPE_OPTION
from app.models.buying import Lot
from app.models.component_demand import ComponentDemand, PurchaseOrderLineDemand
from app.models.orders import PurchaseOrder, PurchaseOrderLine, SalesOrder, SalesOrderLine
from app.models.product import Product
from app.models.quality import ProductSupplier
from app.repositories.base import BaseRepository

# Sales orders whose demand is open (the statuses suppliers may be ordered for).
OPEN_ORDER_STATUSES = (SalesOrderStatus.CONFIRMED.value, SalesOrderStatus.PARTIALLY_SHIPPED.value)
# Purchase orders whose undelivered quantity is still coming.
ON_ORDER_STATUSES = (
    PurchaseOrderStatus.DRAFT.value,
    PurchaseOrderStatus.ISSUED.value,
    PurchaseOrderStatus.ACKNOWLEDGED.value,
    PurchaseOrderStatus.IN_PRODUCTION.value,
    PurchaseOrderStatus.READY.value,
    PurchaseOrderStatus.DISPATCHED.value,
)
_UNSCOPED = {ENTITY_SCOPE_OPTION: False}
_ZERO = Decimal(0)


@dataclass(frozen=True)
class DemandFact:
    """A demand row with what its reads show: the order, the line, the finished product and how
    much live purchase orders cover."""

    row: ComponentDemand
    sales_order_ref: str
    sales_order_status: str
    sales_order_archived: bool
    line_no: int | None
    product_sku: str
    component_sku: str
    component_name: str
    covered: Decimal


@dataclass(frozen=True)
class ComponentFact:
    id: uuid.UUID
    sku: str
    name: str
    unit: str


@dataclass(frozen=True)
class SupplierFact:
    product_id: uuid.UUID
    supplier_id: uuid.UUID
    preferred: bool
    lead_time_days: int | None


@dataclass(frozen=True)
class DemandFilters:
    component_product_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    needs_review: bool | None = None
    include_covered: bool = False


def _covered() -> Any:
    """Σ shares per demand row on purchase orders that aren't cancelled or archived."""
    return (
        select(
            PurchaseOrderLineDemand.component_demand_id.label("demand_id"),
            func.sum(PurchaseOrderLineDemand.quantity).label("covered"),
        )
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLineDemand.purchase_order_id)
        .where(
            PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
            PurchaseOrder.archived_at.is_(None),
        )
        .group_by(PurchaseOrderLineDemand.component_demand_id)
        .subquery("covered")
    )


class ComponentDemandRepository(BaseRepository[ComponentDemand]):
    model = ComponentDemand

    # ------------------------------------------------------------ explosion

    async def sales_order(self, sales_order_id: uuid.UUID) -> SalesOrder | None:
        stmt = select(SalesOrder).where(SalesOrder.id == sales_order_id)
        return (await self.db.execute(stmt.execution_options(**_UNSCOPED))).scalar_one_or_none()

    async def sales_lines(self, sales_order_id: uuid.UUID) -> builtins.list[SalesOrderLine]:
        stmt = (
            select(SalesOrderLine)
            .where(SalesOrderLine.sales_order_id == sales_order_id)
            .order_by(SalesOrderLine.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def suppliers(
        self, product_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[SupplierFact]]:
        """Live suppliers of each product."""
        out: dict[uuid.UUID, builtins.list[SupplierFact]] = {p: [] for p in product_ids}
        if not product_ids:
            return out
        stmt = select(ProductSupplier).where(
            ProductSupplier.product_id.in_(set(product_ids)), ProductSupplier.archived_at.is_(None)
        )
        for s in (await self.db.execute(stmt)).scalars():
            out.setdefault(s.product_id, []).append(
                SupplierFact(s.product_id, s.supplier_id, s.preferred, s.lead_time_days)
            )
        return out

    async def insert_many(self, rows: Sequence[dict[str, Any]]) -> int:
        """Insert demand rows; a line's component already exploded is left as it is."""
        if not rows:
            return 0
        stmt = (
            pg_insert(ComponentDemand)
            .values([{"id": new_id(), **r} for r in rows])
            .on_conflict_do_nothing(constraint="uq_component_demands_line_component")
            .returning(ComponentDemand.id)
        )
        return len(list((await self.db.execute(stmt)).scalars()))

    # ------------------------------------------------------------ review flags

    async def flag_product(
        self,
        product_id: uuid.UUID,
        reason: DemandReviewReason,
        *,
        except_bom_id: uuid.UUID | None = None,
    ) -> int:
        """Flag the rows of open orders for a finished product (all entities)."""
        where: list[ColumnElement[bool]] = [
            ComponentDemand.product_id == product_id,
            ComponentDemand.sales_order_id.in_(
                select(SalesOrder.id).where(SalesOrder.status.in_(OPEN_ORDER_STATUSES))
            ),
        ]
        if except_bom_id is not None:
            where.append(ComponentDemand.bom_id != except_bom_id)
        return await self._flag(where, reason)

    async def flag_order(self, sales_order_id: uuid.UUID, reason: DemandReviewReason) -> int:
        return await self._flag([ComponentDemand.sales_order_id == sales_order_id], reason)

    async def _flag(self, where: list[ColumnElement[bool]], reason: DemandReviewReason) -> int:
        stmt = (
            update(ComponentDemand)
            .where(*where)
            .values(needs_review=True, review_reason=reason.value, updated_at=func.now())
            .execution_options(synchronize_session=False, **_UNSCOPED)
        )
        result: Any = await self.db.execute(stmt)
        return int(result.rowcount or 0)

    # ------------------------------------------------------------ reads

    def _facts(self) -> Select[Any]:
        covered = _covered()
        component = aliased(Product)
        return (
            select(
                ComponentDemand,
                SalesOrder.ref,
                SalesOrder.status,
                SalesOrder.archived_at,
                SalesOrderLine.line_no,
                Product.sku,
                component.sku,
                component.name,
                func.coalesce(covered.c.covered, _ZERO),
            )
            .join(SalesOrder, SalesOrder.id == ComponentDemand.sales_order_id)
            .join(Product, Product.id == ComponentDemand.product_id)
            .join(component, component.id == ComponentDemand.component_product_id)
            .outerjoin(SalesOrderLine, SalesOrderLine.id == ComponentDemand.sales_order_line_id)
            .outerjoin(covered, covered.c.demand_id == ComponentDemand.id)
        )

    async def _run_facts(self, stmt: Select[Any]) -> builtins.list[DemandFact]:
        stmt = stmt.order_by(ComponentDemand.created_at, ComponentDemand.id)
        return [
            DemandFact(
                row=r[0],
                sales_order_ref=r[1],
                sales_order_status=r[2],
                sales_order_archived=r[3] is not None,
                line_no=r[4],
                product_sku=r[5],
                component_sku=r[6],
                component_name=r[7],
                covered=Decimal(r[8]),
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def facts_for_order(self, sales_order_id: uuid.UUID) -> builtins.list[DemandFact]:
        return await self._run_facts(
            self._facts().where(ComponentDemand.sales_order_id == sales_order_id)
        )

    async def facts_by_ids(
        self, ids: Collection[uuid.UUID], *, lock: bool = False
    ) -> builtins.list[DemandFact]:
        if not ids:
            return []
        if lock:
            # Serialise shares on the same rows: open quantity is checked under the lock.
            locked = (
                select(ComponentDemand.id)
                .where(ComponentDemand.id.in_(set(ids)))
                .order_by(ComponentDemand.id)
                .with_for_update()
            )
            await self.db.execute(locked)
        return await self._run_facts(self._facts().where(ComponentDemand.id.in_(set(ids))))

    async def open_facts(self, component_ids: Collection[uuid.UUID]) -> builtins.list[DemandFact]:
        """Every row of the components on live open orders (the suggestion walks all of them)."""
        if not component_ids:
            return []
        return await self._run_facts(
            self._facts().where(
                ComponentDemand.component_product_id.in_(set(component_ids)),
                SalesOrder.status.in_(OPEN_ORDER_STATUSES),
                SalesOrder.archived_at.is_(None),
            )
        )

    async def component_page(
        self, filters: DemandFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[ComponentFact], str | None]:
        """Components with matching demand rows, by SKU (keyset on `(sku, id)`)."""
        covered = _covered()
        rows = (
            select(ComponentDemand.component_product_id)
            .join(SalesOrder, SalesOrder.id == ComponentDemand.sales_order_id)
            .outerjoin(covered, covered.c.demand_id == ComponentDemand.id)
            .where(
                SalesOrder.status.in_(OPEN_ORDER_STATUSES),
                SalesOrder.archived_at.is_(None),
            )
        )
        if filters.component_product_id is not None:
            rows = rows.where(ComponentDemand.component_product_id == filters.component_product_id)
        if filters.sales_order_id is not None:
            rows = rows.where(ComponentDemand.sales_order_id == filters.sales_order_id)
        if filters.needs_review is not None:
            rows = rows.where(ComponentDemand.needs_review.is_(filters.needs_review))
        if not filters.include_covered:
            rows = rows.where(
                ComponentDemand.required_qty > func.coalesce(covered.c.covered, _ZERO)
            )
        size = clamp_limit(limit)
        stmt = select(Product.id, Product.sku, Product.name, Product.unit).where(
            Product.id.in_(rows)
        )
        if cursor is not None:
            after = decode_cursor(cursor, arity=2)
            if not isinstance(after[0], str) or not isinstance(after[1], uuid.UUID):
                raise BadRequestError("This page link is no longer valid. Reload the list.")
            stmt = stmt.where(tuple_(Product.sku, Product.id) > tuple_(after[0], after[1]))
        stmt = stmt.order_by(Product.sku, Product.id).limit(size + 1)
        found = [ComponentFact(r[0], r[1], r[2], r[3]) for r in (await self.db.execute(stmt)).all()]
        if len(found) <= size:
            return found, None
        found = found[:size]
        return found, encode_cursor((found[-1].sku, found[-1].id))

    async def components(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, ComponentFact]:
        if not ids:
            return {}
        stmt = select(Product.id, Product.sku, Product.name, Product.unit).where(
            Product.id.in_(set(ids))
        )
        return {r[0]: ComponentFact(r[0], r[1], r[2], r[3]) for r in (await self.db.execute(stmt))}

    async def available(
        self, product_ids: Collection[uuid.UUID], today: date
    ) -> builtins.list[tuple[uuid.UUID, str, Decimal]]:
        """Free stock per product and unit: available lots, not expired (as `GET /stock`)."""
        if not product_ids:
            return []
        free = case(
            (
                and_(Lot.status == LotStatus.AVAILABLE.value, Lot.expiry_sort >= today),
                Lot.on_hand_qty - Lot.allocated_qty,
            ),
            else_=_ZERO,
        )
        stmt = (
            select(Lot.product_id, Lot.unit, func.sum(free))
            .where(Lot.product_id.in_(set(product_ids)), Lot.status != LotStatus.REVERSED.value)
            .group_by(Lot.product_id, Lot.unit)
        )
        return [(r[0], r[1], Decimal(r[2] or 0)) for r in (await self.db.execute(stmt)).all()]

    async def on_order(
        self, product_ids: Collection[uuid.UUID]
    ) -> builtins.list[tuple[uuid.UUID, str, Decimal]]:
        """Per product and unit: Σ over live PO lines of max(0, quantity - received - shares)."""
        if not product_ids:
            return []
        shares = (
            select(
                PurchaseOrderLineDemand.purchase_order_line_id.label("line_id"),
                func.sum(PurchaseOrderLineDemand.quantity).label("shared"),
            )
            .group_by(PurchaseOrderLineDemand.purchase_order_line_id)
            .subquery("shares")
        )
        left = func.greatest(
            PurchaseOrderLine.quantity
            - PurchaseOrderLine.received_qty
            - func.coalesce(shares.c.shared, _ZERO),
            _ZERO,
        )
        stmt = (
            select(PurchaseOrderLine.product_id, PurchaseOrderLine.unit, func.sum(left))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .outerjoin(shares, shares.c.line_id == PurchaseOrderLine.id)
            .where(
                PurchaseOrderLine.product_id.in_(set(product_ids)),
                PurchaseOrder.status.in_(ON_ORDER_STATUSES),
                PurchaseOrder.archived_at.is_(None),
            )
            .group_by(PurchaseOrderLine.product_id, PurchaseOrderLine.unit)
        )
        return [(r[0], r[1], Decimal(r[2] or 0)) for r in (await self.db.execute(stmt)).all()]

    async def visible_sales_order(self, sales_order_id: uuid.UUID) -> SalesOrder | None:
        """The order, when the caller may see it (entity scope applies)."""
        stmt = select(SalesOrder).where(SalesOrder.id == sales_order_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    # ------------------------------------------------------------ writes

    async def add_shares(
        self, shares: Sequence[PurchaseOrderLineDemand]
    ) -> builtins.list[PurchaseOrderLineDemand]:
        self.db.add_all(shares)
        await self.db.flush()
        return list(shares)

    async def get_for_update(self, id: uuid.UUID) -> ComponentDemand | None:
        stmt = select(ComponentDemand).where(ComponentDemand.id == id).with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


__all__ = [
    "OPEN_ORDER_STATUSES",
    "ComponentDemandRepository",
    "ComponentFact",
    "DemandFact",
    "DemandFilters",
    "SupplierFact",
]
