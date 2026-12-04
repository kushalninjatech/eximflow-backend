"""Data access for supplier RFQs (#235). Tenant-scoped by RLS (a record of another workspace is not
found) and entity-scoped by the session. The list is keyset-paginated newest first; the labels of a
page (products, suppliers) and its quotes load in one query per kind, never per row."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import or_, select

from app.models.party import Contact, Party
from app.models.product import Product
from app.models.supplier_rfq import SupplierRfq, SupplierRfqQuote
from app.repositories.base import BaseRepository
from app.schemas.supplier_rfq import SupplierRfqFilter


@dataclass(frozen=True)
class SupplierLabel:
    id: uuid.UUID
    name: str
    country: str
    roles: tuple[str, ...]
    is_active: bool


@dataclass(frozen=True)
class ProductLabel:
    id: uuid.UUID
    sku: str
    name: str


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SupplierRfqRepository(BaseRepository[SupplierRfq]):
    model = SupplierRfq

    async def get_one(self, rfq_id: uuid.UUID, *, lock: bool = False) -> SupplierRfq | None:
        stmt = select(SupplierRfq).where(SupplierRfq.id == rfq_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, f: SupplierRfqFilter, *, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[SupplierRfq], str | None]:
        stmt = select(SupplierRfq).where(SupplierRfq.archived_at.is_(None))
        if f.status is not None:
            stmt = stmt.where(SupplierRfq.status == f.status.value)
        if f.product_id is not None:
            stmt = stmt.where(SupplierRfq.product_id == f.product_id)
        if f.q:
            pattern = f"%{_escape_like(f.q.strip())}%"
            matching = select(Product.id).where(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.sku.ilike(pattern, escape="\\"),
                )
            )
            stmt = stmt.where(
                or_(
                    SupplierRfq.ref.ilike(pattern, escape="\\"),
                    SupplierRfq.product_id.in_(matching),
                )
            )
        return await self.page(
            stmt,
            sort=[SupplierRfq.created_at, SupplierRfq.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- quotes

    async def quotes_for(
        self, rfq_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[SupplierRfqQuote]]:
        ids = list(rfq_ids)
        out: dict[uuid.UUID, builtins.list[SupplierRfqQuote]] = {i: [] for i in ids}
        if not ids:
            return out
        stmt = (
            select(SupplierRfqQuote)
            .where(SupplierRfqQuote.rfq_id.in_(ids))
            .order_by(SupplierRfqQuote.received_at, SupplierRfqQuote.id)
        )
        for quote in (await self.db.execute(stmt)).scalars():
            out[quote.rfq_id].append(quote)
        return out

    async def quote_of(
        self, rfq_id: uuid.UUID, supplier_id: uuid.UUID, *, lock: bool = False
    ) -> SupplierRfqQuote | None:
        stmt = select(SupplierRfqQuote).where(
            SupplierRfqQuote.rfq_id == rfq_id, SupplierRfqQuote.supplier_id == supplier_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def quote(self, rfq_id: uuid.UUID, quote_id: uuid.UUID) -> SupplierRfqQuote | None:
        stmt = select(SupplierRfqQuote).where(
            SupplierRfqQuote.rfq_id == rfq_id, SupplierRfqQuote.id == quote_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def add_quote(self, quote: SupplierRfqQuote) -> SupplierRfqQuote:
        self.db.add(quote)
        await self.db.flush()
        return quote

    # ---------------------------------------------------------------- what an RFQ points at

    async def products(
        self, ids: Iterable[uuid.UUID], *, live_only: bool = False
    ) -> dict[uuid.UUID, ProductLabel]:
        wanted = set(ids)
        if not wanted:
            return {}
        stmt = select(Product.id, Product.sku, Product.name).where(Product.id.in_(wanted))
        if live_only:
            stmt = stmt.where(Product.archived_at.is_(None))
        return {r[0]: ProductLabel(r[0], r[1], r[2]) for r in (await self.db.execute(stmt)).all()}

    async def suppliers(
        self, ids: Iterable[uuid.UUID], *, live_only: bool = False
    ) -> dict[uuid.UUID, SupplierLabel]:
        wanted = set(ids)
        if not wanted:
            return {}
        stmt = select(
            Party.id,
            Party.display_name,
            Party.legal_name,
            Party.country,
            Party.roles,
            Party.is_active,
        ).where(Party.id.in_(wanted))
        if live_only:
            stmt = stmt.where(Party.archived_at.is_(None))
        return {
            r[0]: SupplierLabel(r[0], r[1] or r[2], r[3], tuple(r[4]), bool(r[5]))
            for r in (await self.db.execute(stmt)).all()
        }

    async def email_contacts(self, party_id: uuid.UUID) -> builtins.list[Contact]:
        """Contacts with an email, primary first."""
        stmt = (
            select(Contact)
            .where(
                Contact.party_id == party_id,
                Contact.archived_at.is_(None),
                Contact.email.is_not(None),
            )
            .order_by(Contact.is_primary.desc(), Contact.created_at, Contact.id)
        )
        return list((await self.db.execute(stmt)).scalars())
