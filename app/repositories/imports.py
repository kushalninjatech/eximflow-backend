"""Imports, their rows, and the read-only master-data lookups intake and imports need."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.imports import Import, ImportRow
from app.models.party import Contact, Party
from app.models.product import Product
from app.repositories.base import BaseRepository


class ImportRepository(BaseRepository[Import]):
    model = Import

    async def list_recent(
        self, *, cursor: str | None, limit: int | None
    ) -> tuple[list[Import], str | None]:
        return await self.page(
            select(Import),
            sort=[Import.created_at, Import.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )


class ImportRowRepository(BaseRepository[ImportRow]):
    model = ImportRow

    async def add_many(self, rows: Sequence[ImportRow]) -> None:
        self.db.add_all(rows)
        await self.db.flush()

    async def for_import(
        self,
        import_id: uuid.UUID,
        *,
        statuses: Collection[str] | None = None,
        before: int | None = None,
    ) -> builtins.list[ImportRow]:
        """Rows in row order; only `statuses` when given; only rows above `before`."""
        stmt = select(ImportRow).where(ImportRow.import_id == import_id)
        if statuses is not None:
            stmt = stmt.where(ImportRow.status.in_(list(statuses)))
        if before is not None:
            stmt = stmt.where(ImportRow.row_number < before)
        return list((await self.db.execute(stmt.order_by(ImportRow.row_number))).scalars())

    async def page_for_import(
        self,
        import_id: uuid.UUID,
        *,
        statuses: Collection[str] | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[ImportRow], str | None]:
        stmt = select(ImportRow).where(ImportRow.import_id == import_id)
        if statuses:
            stmt = stmt.where(ImportRow.status.in_(list(statuses)))
        return await self.page(
            stmt, sort=[ImportRow.row_number, ImportRow.id], cursor=cursor, limit=limit
        )

    async def get_by_number(
        self, import_id: uuid.UUID, row_number: int, *, lock: bool = False
    ) -> ImportRow | None:
        stmt = select(ImportRow).where(
            ImportRow.import_id == import_id, ImportRow.row_number == row_number
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def counts(self, import_id: uuid.UUID) -> dict[str, int]:
        """Rows per status."""
        stmt = (
            select(ImportRow.status, func.count())
            .where(ImportRow.import_id == import_id)
            .group_by(ImportRow.status)
        )
        return {status: count for status, count in (await self.db.execute(stmt)).all()}

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Everything inside is undone together if it raises; the request transaction lives on
        (one row of an import that a service refuses doesn't undo the others)."""
        async with self.db.begin_nested():
            yield


class MasterDataLookupRepository:
    """Read-only lookups over parties and products for dedupe and the security screen."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def party_email_domains(self) -> list[str]:
        stmt = (
            select(func.unnest(Party.email_domains)).where(Party.archived_at.is_(None)).distinct()
        )
        return [d for d in (await self.db.execute(stmt)).scalars() if d]

    async def party_for_domain(self, domain: str) -> uuid.UUID | None:
        stmt = (
            select(Party.id)
            .where(Party.archived_at.is_(None), Party.email_domains.contains([domain.lower()]))
            .order_by(Party.created_at)
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def party_for_contact(self, address: str) -> uuid.UUID | None:
        """A party whose contact has this email or WhatsApp number."""
        stmt = (
            select(Contact.party_id)
            .where(
                Contact.archived_at.is_(None),
                (func.lower(Contact.email) == address.lower())
                | (Contact.whatsapp == address)
                | (Contact.phone == address),
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def parties_for_dedupe(self) -> list[Party]:
        stmt = select(Party).where(Party.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())

    async def parties_for_links(self) -> list[Party]:
        """Every party, archived ones too (a contacts import says when a name is archived)."""
        return list((await self.db.execute(select(Party))).scalars())

    async def contacts_for_dedupe(self) -> list[Contact]:
        stmt = select(Contact).where(Contact.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())

    async def products_for_dedupe(self) -> list[Product]:
        stmt = select(Product).where(Product.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())
