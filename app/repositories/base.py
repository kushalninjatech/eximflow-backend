"""Generic async repository — the shared CRUD every concrete repo inherits.

Repositories are the ONLY layer that touches the DB. Services depend on these, never on the session
directly. The session they get is already tenant-scoped (`tenant_session`), so RLS filters every
query; repositories never add `tenant_id` filters by hand and never take a tenant id as a parameter.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.pagination import CursorValue, clamp_limit, decode_cursor, encode_cursor
from app.db.base import Base


class BaseRepository[ModelT: Base]:
    model: type[ModelT]

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, id: uuid.UUID) -> ModelT | None:
        return await self.db.get(self.model, id)

    async def get_for_update(self, id: uuid.UUID) -> ModelT | None:
        """Row lock for the single-writer pattern (ADR 0002). Hold it only for the domain write."""
        return await self.db.get(self.model, id, with_for_update=True)

    async def list(self, *, limit: int = 50, offset: int = 0) -> Sequence[ModelT]:
        result = await self.db.execute(select(self.model).limit(limit).offset(offset))
        return result.scalars().all()

    async def page(
        self,
        stmt: Select[tuple[ModelT]],
        *,
        sort: Sequence[InstrumentedAttribute[CursorValue]],
        cursor: str | None,
        limit: int | None,
        descending: bool = False,
    ) -> tuple[builtins.list[ModelT], str | None]:
        """Keyset pagination over `sort` (end it with a unique column, usually `id`).

        Returns the page and the cursor for the next one (None on the last page).
        """
        size = clamp_limit(limit)
        key = tuple_(*sort)
        if cursor is not None:
            after = decode_cursor(cursor, arity=len(sort))
            stmt = stmt.where(key < tuple_(*after) if descending else key > tuple_(*after))
        order = [c.desc() for c in sort] if descending else [c.asc() for c in sort]
        rows = list((await self.db.execute(stmt.order_by(*order).limit(size + 1))).scalars())
        if len(rows) <= size:
            return rows, None
        rows = rows[:size]
        last = rows[-1]
        return rows, encode_cursor(tuple(getattr(last, c.key) for c in sort))

    async def add(self, obj: ModelT) -> ModelT:
        self.db.add(obj)
        await self.db.flush()  # assign PK/defaults without ending the transaction
        return obj

    async def delete(self, obj: ModelT) -> None:
        await self.db.delete(obj)
        await self.db.flush()
