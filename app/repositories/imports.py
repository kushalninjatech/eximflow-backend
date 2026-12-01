"""Imports, their rows, and the read-only master-data lookups intake and imports need."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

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

    async def for_import(self, import_id: uuid.UUID) -> list[ImportRow]:
        stmt = (
            select(ImportRow).where(ImportRow.import_id == import_id).order_by(ImportRow.row_number)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def errors_for_import(self, import_id: uuid.UUID, *, limit: int = 200) -> list[ImportRow]:
        stmt = (
            select(ImportRow)
            .where(ImportRow.import_id == import_id, ImportRow.status == "error")
            .order_by(ImportRow.row_number)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())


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

    async def products_for_dedupe(self) -> list[Product]:
        stmt = select(Product).where(Product.archived_at.is_(None))
        return list((await self.db.execute(stmt)).scalars())
