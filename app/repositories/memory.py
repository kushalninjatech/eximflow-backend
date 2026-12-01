"""Memory items (ADR 0060). RLS scopes every query to the session's tenant."""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, and_, or_, select

from app.core.purser_constants import MemoryStatus
from app.models.memory import MemoryItem
from app.repositories.base import BaseRepository

type ScopeKey = tuple[str, uuid.UUID | None, str | None]


def _valid_at(now: datetime) -> ColumnElement[bool]:
    return and_(
        or_(MemoryItem.valid_from.is_(None), MemoryItem.valid_from <= now),
        or_(MemoryItem.valid_to.is_(None), MemoryItem.valid_to > now),
    )


def _scope_match(scopes: Sequence[ScopeKey]) -> ColumnElement[bool]:
    clauses: list[ColumnElement[bool]] = []
    for scope, scope_id, scope_key in scopes:
        clause = MemoryItem.scope == scope
        if scope_id is not None:
            clause = and_(clause, MemoryItem.scope_id == scope_id)
        if scope_key is not None:
            clause = and_(clause, MemoryItem.scope_key == scope_key)
        clauses.append(clause)
    return or_(*clauses) if clauses else MemoryItem.id.is_(None)


class MemoryItemRepository(BaseRepository[MemoryItem]):
    model = MemoryItem

    async def get_locked(self, memory_id: uuid.UUID) -> MemoryItem | None:
        return await self.get_for_update(memory_id)

    async def by_dedupe_key(self, key: str) -> MemoryItem | None:
        stmt = select(MemoryItem).where(MemoryItem.dedupe_key == key)
        return (await self.db.execute(stmt)).scalars().first()

    async def search(
        self,
        *,
        status: str | None,
        scope: str | None,
        scope_id: uuid.UUID | None,
        needs_review: bool | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[MemoryItem], str | None]:
        stmt = select(MemoryItem)
        if status is not None:
            stmt = stmt.where(MemoryItem.status == status)
        if scope is not None:
            stmt = stmt.where(MemoryItem.scope == scope)
        if scope_id is not None:
            stmt = stmt.where(MemoryItem.scope_id == scope_id)
        if needs_review is not None:
            stmt = stmt.where(MemoryItem.needs_review.is_(needs_review))
        return await self.page(
            stmt,
            sort=[MemoryItem.created_at, MemoryItem.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def confirmed_in_scopes(
        self, scopes: Sequence[ScopeKey] | None, *, now: datetime, limit: int
    ) -> builtins.list[MemoryItem]:
        """Postgres-only retrieval (no vectors): confirmed, valid, in these scopes (None: any),
        newest first."""
        stmt = select(MemoryItem).where(
            MemoryItem.status == MemoryStatus.CONFIRMED.value, _valid_at(now)
        )
        if scopes is not None:
            stmt = stmt.where(_scope_match(scopes))
        stmt = stmt.order_by(MemoryItem.confirmed_at.desc(), MemoryItem.id).limit(limit)
        return list((await self.db.execute(stmt)).scalars())

    async def confirmed_by_ids(
        self, ids: Sequence[uuid.UUID], *, now: datetime, scopes: Sequence[ScopeKey] | None = None
    ) -> builtins.list[MemoryItem]:
        """The Postgres gate after a vector search: only confirmed, currently valid rows."""
        if not ids:
            return []
        stmt = select(MemoryItem).where(
            MemoryItem.id.in_(ids),
            MemoryItem.status == MemoryStatus.CONFIRMED.value,
            _valid_at(now),
        )
        if scopes is not None:
            stmt = stmt.where(_scope_match(scopes))
        return list((await self.db.execute(stmt)).scalars())

    async def for_scope(
        self, scope: str, scope_id: uuid.UUID, *, statuses: Sequence[str]
    ) -> builtins.list[MemoryItem]:
        stmt = (
            select(MemoryItem)
            .where(
                MemoryItem.scope == scope,
                MemoryItem.scope_id == scope_id,
                MemoryItem.status.in_(statuses),
            )
            .order_by(MemoryItem.created_at.desc(), MemoryItem.id)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def live(self, *, statuses: Sequence[str]) -> builtins.list[MemoryItem]:
        stmt = (
            select(MemoryItem)
            .where(MemoryItem.status.in_(statuses))
            .order_by(MemoryItem.created_at, MemoryItem.id)
            .with_for_update()
        )
        return list((await self.db.execute(stmt)).scalars())

    async def unindexed_confirmed(self, *, limit: int) -> builtins.list[MemoryItem]:
        stmt = (
            select(MemoryItem)
            .where(
                MemoryItem.status == MemoryStatus.CONFIRMED.value,
                MemoryItem.indexed_at.is_(None),
            )
            .order_by(MemoryItem.created_at, MemoryItem.id)
            .limit(limit)
        )
        return list((await self.db.execute(stmt)).scalars())
