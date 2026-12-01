"""Price lists, their buyers, lines and quantity breaks (ADR 0083). Tenant-scoped through RLS.

Reads that build a page or a lookup load children for many rows in one query each (buyers, line
counts, breaks), never per row.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, delete, exists, func, or_, select

from app.models.party import Party
from app.models.price_list import PriceList, PriceListBreak, PriceListBuyer, PriceListLine
from app.models.product import Product
from app.models.product_catalog import ProductPacking
from app.repositories.base import BaseRepository

# A product on more lists than this is still priced; the explanation lists the first ones.
LOOKUP_CANDIDATES = 200


@dataclass(frozen=True)
class BuyerRef:
    id: uuid.UUID
    name: str
    country: str | None
    archived_at: datetime | None


@dataclass(frozen=True)
class LineRow:
    line: PriceListLine
    sku: str
    product_name: str
    product_unit: str
    product_category: str
    product_archived: bool
    packing_name: str | None


class PriceListRepository(BaseRepository[PriceList]):
    model = PriceList

    async def search(
        self,
        *,
        status: str | None,
        currency: str | None,
        q: str | None,
        buyer_id: uuid.UUID | None,
        product_id: uuid.UUID | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[PriceList], str | None]:
        where: list[ColumnElement[bool]] = []
        if not include_archived:
            where.append(PriceList.archived_at.is_(None))
        if status:
            where.append(PriceList.status == status)
        if currency:
            where.append(PriceList.currency == currency)
        if q:
            pattern = f"%{q.strip()}%"
            where.append(or_(PriceList.name.ilike(pattern), PriceList.ref.ilike(pattern)))
        if buyer_id is not None:
            where.append(
                exists().where(
                    PriceListBuyer.price_list_id == PriceList.id,
                    PriceListBuyer.party_id == buyer_id,
                )
            )
        if product_id is not None:
            where.append(
                exists().where(
                    PriceListLine.price_list_id == PriceList.id,
                    PriceListLine.product_id == product_id,
                )
            )
        stmt = select(PriceList).where(*where)
        return await self.page(
            stmt, sort=[PriceList.name, PriceList.id], cursor=cursor, limit=limit
        )

    # ---------------------------------------------------------------- buyers

    async def buyers_of(
        self, list_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[BuyerRef]]:
        out: dict[uuid.UUID, builtins.list[BuyerRef]] = {i: [] for i in list_ids}
        if not list_ids:
            return out
        stmt = (
            select(PriceListBuyer.price_list_id, Party)
            .join(Party, Party.id == PriceListBuyer.party_id)
            .where(PriceListBuyer.price_list_id.in_(list_ids))
            .order_by(Party.legal_name, Party.id)
        )
        for list_id, party in (await self.db.execute(stmt)).all():
            out[list_id].append(_buyer(party))
        return out

    async def parties(self, party_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, BuyerRef]:
        if not party_ids:
            return {}
        stmt = select(Party).where(Party.id.in_(party_ids))
        return {p.id: _buyer(p) for p in (await self.db.execute(stmt)).scalars()}

    async def set_buyers(
        self, tenant_id: uuid.UUID, list_id: uuid.UUID, party_ids: Sequence[uuid.UUID]
    ) -> None:
        await self.db.execute(delete(PriceListBuyer).where(PriceListBuyer.price_list_id == list_id))
        self.db.add_all(
            PriceListBuyer(tenant_id=tenant_id, price_list_id=list_id, party_id=p)
            for p in dict.fromkeys(party_ids)
        )
        await self.db.flush()

    # ---------------------------------------------------------------- lines

    async def line_counts(self, list_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not list_ids:
            return {}
        stmt = (
            select(PriceListLine.price_list_id, func.count())
            .where(PriceListLine.price_list_id.in_(list_ids))
            .group_by(PriceListLine.price_list_id)
        )
        return {r[0]: int(r[1]) for r in (await self.db.execute(stmt)).all()}

    async def lines_of(self, list_id: uuid.UUID) -> builtins.list[LineRow]:
        stmt = (
            select(
                PriceListLine,
                Product.sku,
                Product.name,
                Product.unit,
                Product.category,
                Product.archived_at,
                ProductPacking.name,
            )
            .join(Product, Product.id == PriceListLine.product_id)
            .outerjoin(ProductPacking, ProductPacking.id == PriceListLine.packing_id)
            .where(PriceListLine.price_list_id == list_id)
            .order_by(PriceListLine.position, PriceListLine.id)
        )
        return [
            LineRow(line, sku, name, unit, category, archived is not None, packing)
            for line, sku, name, unit, category, archived, packing in (
                await self.db.execute(stmt)
            ).all()
        ]

    async def breaks_of(
        self, line_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[PriceListBreak]]:
        out: dict[uuid.UUID, builtins.list[PriceListBreak]] = {i: [] for i in line_ids}
        if not line_ids:
            return out
        stmt = (
            select(PriceListBreak)
            .where(PriceListBreak.line_id.in_(line_ids))
            .order_by(PriceListBreak.line_id, PriceListBreak.min_quantity)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.line_id].append(row)
        return out

    async def replace_lines(
        self,
        list_id: uuid.UUID,
        lines: Sequence[tuple[PriceListLine, Sequence[PriceListBreak]]],
    ) -> None:
        """The grid save: every line (and its breaks, by FK cascade) is replaced."""
        await self.db.execute(delete(PriceListLine).where(PriceListLine.price_list_id == list_id))
        self.db.add_all(line for line, _ in lines)
        await self.db.flush()
        self.db.add_all(b for _, breaks in lines for b in breaks)
        await self.db.flush()

    async def add_lines(
        self, lines: Sequence[tuple[PriceListLine, Sequence[PriceListBreak]]]
    ) -> None:
        self.db.add_all(line for line, _ in lines)
        await self.db.flush()
        self.db.add_all(b for _, breaks in lines for b in breaks)
        await self.db.flush()

    # ---------------------------------------------------------------- lookups and validation

    async def candidates_for(
        self, product_id: uuid.UUID
    ) -> builtins.list[tuple[PriceList, PriceListLine]]:
        """Every line for the product on a live list (any status: the explanation says why a
        draft doesn't apply)."""
        stmt = (
            select(PriceList, PriceListLine)
            .join(PriceListLine, PriceListLine.price_list_id == PriceList.id)
            .where(PriceListLine.product_id == product_id, PriceList.archived_at.is_(None))
            .order_by(PriceList.created_at.desc(), PriceList.id, PriceListLine.id)
            .limit(LOOKUP_CANDIDATES)
        )
        return [(pl, line) for pl, line in (await self.db.execute(stmt)).all()]

    async def products(self, product_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Product]:
        if not product_ids:
            return {}
        stmt = select(Product).where(Product.id.in_(product_ids))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}

    async def packings(self, packing_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, ProductPacking]:
        if not packing_ids:
            return {}
        stmt = select(ProductPacking).where(ProductPacking.id.in_(packing_ids))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}


def _buyer(party: Party) -> BuyerRef:
    return BuyerRef(party.id, party.legal_name, party.country, party.archived_at)
