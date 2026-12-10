"""Reads for operator emails (#712): which outbox keys exist already."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.outbox import OutboxItem


class OperatorMailRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def existing_keys(self, keys: Sequence[str]) -> set[str]:
        """The idempotency keys among `keys` already in this workspace's outbox."""
        stmt = select(OutboxItem.idempotency_key).where(OutboxItem.idempotency_key.in_(keys))
        return set((await self.db.execute(stmt)).scalars())
