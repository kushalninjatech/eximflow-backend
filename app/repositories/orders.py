"""Data access for requirements, quotations, sales orders and purchase orders (tenant-scoped by RLS).

Lists are keyset-paginated newest first. Boards (`group_by`) use one aggregate query for counts and
value sums per currency, and one window query for the first rows of every group.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Literal, cast

from sqlalchemy import (
    ColumnElement,
    delete,
    exists,
    func,
    or_,
    select,
)
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.order_constants import PurchaseOrderStatus, QuotationStatus, SalesOrderStatus
from app.models.orders import (
    PurchaseOrder,
    PurchaseOrderLine,
    Quotation,
    QuotationLine,
    Requirement,
    RequirementLine,
    SalesOrder,
    SalesOrderLine,
)
from app.models.party import Party
from app.models.product import Product
from app.repositories.base import BaseRepository

type Header = Requirement | Quotation | SalesOrder | PurchaseOrder
type Line = RequirementLine | QuotationLine | SalesOrderLine | PurchaseOrderLine


@dataclass(frozen=True)
class ListFilters:
    statuses: tuple[str, ...] | None = None
    party_id: uuid.UUID | None = None
    q: str | None = None
    requirement_id: uuid.UUID | None = None
    sales_order_id: uuid.UUID | None = None
    # Archived drafts stay out of lists and board sums unless asked for (ADR 0089).
    include_archived: bool = False
    # --- #653 enquiry owner: "none" = unassigned, a user id = that member. Honoured only by
    # repositories whose model has `owner_user_id`.
    owner: Literal["none"] | uuid.UUID | None = None


@dataclass(frozen=True)
class GroupStat:
    key: str | uuid.UUID | None
    currency: str | None
    count: int
    amount: Decimal | None


def _like(q: str) -> str:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class _HeaderRepository[M: Header](BaseRepository[M]):
    """Shared list / board / lookup queries for the four commercial documents."""

    party_attr: ClassVar[str] = "customer_id"
    line_model: ClassVar[type[Line]]
    line_fk: ClassVar[str]
    priced: ClassVar[bool] = True

    def _col(self, name: str) -> InstrumentedAttribute[object]:
        col: InstrumentedAttribute[object] = getattr(self.model, name)
        return col

    def _where(self, f: ListFilters) -> list[ColumnElement[bool]]:
        m = self.model
        clauses: list[ColumnElement[bool]] = []
        if not f.include_archived:
            clauses.append(m.archived_at.is_(None))
        if f.statuses is not None:
            clauses.append(m.status.in_(f.statuses))
        if f.party_id is not None:
            clauses.append(self._col(self.party_attr) == f.party_id)
        if f.requirement_id is not None:
            clauses.append(self._col("requirement_id") == f.requirement_id)
        if f.sales_order_id is not None:
            clauses.append(self._col("sales_order_id") == f.sales_order_id)
        if f.owner is not None and hasattr(m, "owner_user_id"):
            owner_col = self._col("owner_user_id")
            clauses.append(owner_col.is_(None) if f.owner == "none" else owner_col == f.owner)
        if f.q and f.q.strip():
            pattern = _like(f.q)
            line = self.line_model
            parties = select(Party.id).where(
                or_(
                    Party.legal_name.ilike(pattern, escape="\\"),
                    Party.display_name.ilike(pattern, escape="\\"),
                )
            )
            line_hit = exists().where(
                getattr(line, self.line_fk) == m.id,
                line.description.ilike(pattern, escape="\\"),
            )
            clauses.append(
                or_(
                    m.ref.ilike(pattern, escape="\\"),
                    self._col(self.party_attr).in_(parties),
                    line_hit,
                )
            )
        return clauses

    async def search(
        self, filters: ListFilters, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[M], str | None]:
        stmt = select(self.model).where(*self._where(filters))
        return await self.page(
            stmt,
            sort=[self.model.created_at, self.model.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    def _group_col(self, group: str) -> InstrumentedAttribute[object]:
        return self._col("status" if group == "stage" else self.party_attr)

    async def group_stats(self, filters: ListFilters, group: str) -> builtins.list[GroupStat]:
        col = self._group_col(group)
        where = self._where(filters)
        if self.priced:
            currency = self._col("currency")
            amount = self._col("total_amount")
            stmt = (
                select(col, currency, func.count(), func.sum(amount))
                .where(*where)
                .group_by(col, currency)
            )
            priced = (await self.db.execute(stmt)).tuples().all()
            return [
                GroupStat(
                    cast(str | uuid.UUID | None, r[0]),
                    cast(str, r[1]),
                    int(r[2]),
                    cast(Decimal | None, r[3]),
                )
                for r in priced
            ]
        stmt2 = select(col, func.count()).where(*where).group_by(col)
        counted = (await self.db.execute(stmt2)).tuples().all()
        return [
            GroupStat(cast(str | uuid.UUID | None, r[0]), None, int(r[1]), None) for r in counted
        ]

    async def group_heads(
        self, filters: ListFilters, group: str, per_group: int
    ) -> builtins.list[tuple[M, int]]:
        """The newest `per_group + 1` rows of every group (the extra one says "there is more")."""
        m = self.model
        col = self._group_col(group)
        rn = (
            func.row_number()
            .over(partition_by=col, order_by=(m.created_at.desc(), m.id.desc()))
            .label("rn")
        )
        sub = select(m).add_columns(rn).where(*self._where(filters)).subquery()
        row = aliased(m, sub)
        stmt = select(row, sub.c.rn).where(sub.c.rn <= per_group + 1).order_by(sub.c.rn)
        return [(r[0], int(r[1])) for r in (await self.db.execute(stmt)).all()]

    async def get_one(self, id: uuid.UUID, *, lock: bool = False) -> M | None:
        stmt = select(self.model).where(self.model.id == id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class _LineRepository[L: Line](BaseRepository[L]):
    fk: ClassVar[str]

    async def for_parent(self, parent_id: uuid.UUID) -> builtins.list[L]:
        stmt = (
            select(self.model)
            .where(getattr(self.model, self.fk) == parent_id)
            .order_by(self.model.line_no)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_parents(
        self, parent_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[L]]:
        out: dict[uuid.UUID, builtins.list[L]] = {pid: [] for pid in parent_ids}
        if not parent_ids:
            return out
        fk = getattr(self.model, self.fk)
        stmt = select(self.model).where(fk.in_(parent_ids)).order_by(fk, self.model.line_no)
        for ln in (await self.db.execute(stmt)).scalars():
            out[getattr(ln, self.fk)].append(ln)
        return out

    async def replace(self, parent_id: uuid.UUID, lines: Sequence[L]) -> builtins.list[L]:
        await self.db.execute(delete(self.model).where(getattr(self.model, self.fk) == parent_id))
        self.db.add_all(lines)
        await self.db.flush()
        return list(lines)


# ---------------------------------------------------------------- requirements


class RequirementRepository(_HeaderRepository[Requirement]):
    model = Requirement
    line_model = RequirementLine
    line_fk = "requirement_id"
    priced = False


class RequirementLineRepository(_LineRepository[RequirementLine]):
    model = RequirementLine
    fk = "requirement_id"


# ---------------------------------------------------------------- quotations


@dataclass(frozen=True)
class PriceHit:
    product_id: uuid.UUID
    unit_price: Decimal
    incoterm: str | None
    ref: str
    revision: int | None
    at: datetime
    source: str  # "quotation" | "sales_order"


class QuotationRepository(_HeaderRepository[Quotation]):
    model = Quotation
    line_model = QuotationLine
    line_fk = "quotation_id"

    async def revisions(self, ref: str) -> builtins.list[Quotation]:
        stmt = select(Quotation).where(Quotation.ref == ref).order_by(Quotation.revision)
        return list((await self.db.execute(stmt)).scalars())

    async def for_requirement(self, requirement_id: uuid.UUID) -> builtins.list[Quotation]:
        stmt = (
            select(Quotation)
            .where(Quotation.requirement_id == requirement_id)
            .order_by(Quotation.created_at, Quotation.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def superseded_by(self, quotation_id: uuid.UUID) -> Quotation | None:
        stmt = select(Quotation).where(Quotation.supersedes_id == quotation_id)
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_source_approval(self, approval_id: uuid.UUID) -> Quotation | None:
        """The quotation created from an approved Purser draft (#632), in any entity."""
        stmt = select(Quotation).where(Quotation.source_approval_id == approval_id)
        return (
            await self.db.execute(stmt.execution_options(entity_scope=False))
        ).scalar_one_or_none()

    async def customer_prices(
        self,
        customer_id: uuid.UUID,
        product_ids: Sequence[uuid.UUID],
        currency: str,
        *,
        limit: int = 500,
    ) -> builtins.list[PriceHit]:
        """Unit prices quoted to `customer_id` for these products (any non-draft quotation)."""
        if not product_ids:
            return []
        stmt = (
            select(
                QuotationLine.product_id,
                QuotationLine.unit_price,
                Quotation.incoterm,
                Quotation.ref,
                Quotation.revision,
                func.coalesce(Quotation.sent_at, Quotation.created_at),
            )
            .join(Quotation, Quotation.id == QuotationLine.quotation_id)
            .where(
                Quotation.customer_id == customer_id,
                Quotation.currency == currency,
                Quotation.status != QuotationStatus.DRAFT.value,
                QuotationLine.product_id.in_(product_ids),
                QuotationLine.unit_price.is_not(None),
            )
            .order_by(func.coalesce(Quotation.sent_at, Quotation.created_at).desc())
            .limit(limit)
        )
        return [
            PriceHit(r[0], r[1], r[2], r[3], r[4], r[5], "quotation")
            for r in (await self.db.execute(stmt)).all()
            if r[0] is not None and r[1] is not None
        ]


class QuotationLineRepository(_LineRepository[QuotationLine]):
    model = QuotationLine
    fk = "quotation_id"


# ---------------------------------------------------------------- sales orders


class SalesOrderRepository(_HeaderRepository[SalesOrder]):
    model = SalesOrder
    line_model = SalesOrderLine
    line_fk = "sales_order_id"

    async def by_quotation(self, quotation_id: uuid.UUID) -> SalesOrder | None:
        stmt = select(SalesOrder).where(SalesOrder.quotation_id == quotation_id)
        return (await self.db.execute(stmt)).scalars().first()

    async def ref_taken(self, ref: str) -> bool:
        """An order of this workspace has this number (archived ones too: numbers are unique)."""
        stmt = select(SalesOrder.id).where(func.upper(SalesOrder.ref) == ref.upper()).limit(1)
        return (await self.db.execute(stmt)).first() is not None

    async def pi_number_taken(self, pi_number: str) -> bool:
        stmt = (
            select(SalesOrder.id)
            .where(func.upper(SalesOrder.pi_number) == pi_number.upper())
            .limit(1)
        )
        return (await self.db.execute(stmt)).first() is not None

    async def customer_prices(
        self,
        customer_id: uuid.UUID,
        product_ids: Sequence[uuid.UUID],
        currency: str,
        *,
        limit: int = 500,
    ) -> builtins.list[PriceHit]:
        """Unit prices this customer ordered at (any order that wasn't cancelled)."""
        if not product_ids:
            return []
        stmt = (
            select(
                SalesOrderLine.product_id,
                SalesOrderLine.unit_price,
                SalesOrder.incoterm,
                SalesOrder.ref,
                SalesOrder.created_at,
            )
            .join(SalesOrder, SalesOrder.id == SalesOrderLine.sales_order_id)
            .where(
                SalesOrder.customer_id == customer_id,
                SalesOrder.currency == currency,
                SalesOrder.status != SalesOrderStatus.CANCELLED.value,
                SalesOrder.archived_at.is_(None),
                SalesOrderLine.product_id.in_(product_ids),
                SalesOrderLine.unit_price.is_not(None),
            )
            .order_by(SalesOrder.created_at.desc())
            .limit(limit)
        )
        return [
            PriceHit(r[0], r[1], r[2], r[3], None, r[4], "sales_order")
            for r in (await self.db.execute(stmt)).all()
            if r[1] is not None
        ]


class SalesOrderLineRepository(_LineRepository[SalesOrderLine]):
    model = SalesOrderLine
    fk = "sales_order_id"


# ---------------------------------------------------------------- purchase orders


@dataclass(frozen=True)
class CostHit:
    product_id: uuid.UUID
    unit_cost: Decimal
    supplier_id: uuid.UUID
    ref: str
    at: datetime


class PurchaseOrderRepository(_HeaderRepository[PurchaseOrder]):
    model = PurchaseOrder
    line_model = PurchaseOrderLine
    line_fk = "purchase_order_id"
    party_attr = "supplier_id"

    def _group_col(self, group: str) -> InstrumentedAttribute[object]:
        return self._col("status" if group == "stage" else "supplier_id")

    async def latest_costs(
        self, product_ids: Sequence[uuid.UUID], currency: str
    ) -> dict[uuid.UUID, CostHit]:
        """The most recent supplier price per product from purchase orders that weren't
        cancelled, in `currency`."""
        if not product_ids:
            return {}
        stmt = (
            select(
                PurchaseOrderLine.product_id,
                PurchaseOrderLine.unit_price,
                PurchaseOrder.supplier_id,
                PurchaseOrder.ref,
                PurchaseOrder.created_at,
            )
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .where(
                PurchaseOrder.currency == currency,
                PurchaseOrder.status.not_in(
                    [PurchaseOrderStatus.CANCELLED.value, PurchaseOrderStatus.DRAFT.value]
                ),
                PurchaseOrderLine.product_id.in_(product_ids),
                PurchaseOrderLine.unit_price.is_not(None),
            )
            .order_by(PurchaseOrder.created_at.desc(), PurchaseOrderLine.line_no)
        )
        out: dict[uuid.UUID, CostHit] = {}
        for r in (await self.db.execute(stmt)).all():
            if r[1] is not None:
                out.setdefault(r[0], CostHit(r[0], r[1], r[2], r[3], r[4]))
        return out


class PurchaseOrderLineRepository(_LineRepository[PurchaseOrderLine]):
    model = PurchaseOrderLine
    fk = "purchase_order_id"

    async def ordered_sales_lines(
        self, sales_order_line_ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Sales order lines already on a purchase order that isn't cancelled."""
        if not sales_order_line_ids:
            return set()
        stmt = (
            select(PurchaseOrderLine.sales_order_line_id)
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
            .where(
                PurchaseOrderLine.sales_order_line_id.in_(sales_order_line_ids),
                PurchaseOrder.status != PurchaseOrderStatus.CANCELLED.value,
                PurchaseOrder.archived_at.is_(None),
            )
        )
        return {r for r in (await self.db.execute(stmt)).scalars() if r is not None}


# ---------------------------------------------------------------- master data lookups


@dataclass(frozen=True)
class PartyRef:
    id: uuid.UUID
    name: str
    roles: tuple[str, ...]
    default_currency: str | None
    country: str | None = None


class OrderLookupRepository(BaseRepository[Party]):
    """Party and product lookups the commercial module needs (live rows only)."""

    model = Party

    async def parties(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, PartyRef]:
        unique = list({i for i in ids if i is not None})
        if not unique:
            return {}
        stmt = select(
            Party.id,
            Party.legal_name,
            Party.display_name,
            Party.roles,
            Party.default_currency,
            Party.country,
        ).where(Party.id.in_(unique), Party.archived_at.is_(None))
        return {
            r[0]: PartyRef(r[0], r[2] or r[1], tuple(r[3]), r[4], r[5])
            for r in (await self.db.execute(stmt)).all()
        }

    async def live_products(self, ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        unique = list(set(ids))
        if not unique:
            return set()
        stmt = select(Product.id).where(Product.id.in_(unique), Product.archived_at.is_(None))
        return set((await self.db.execute(stmt)).scalars())
