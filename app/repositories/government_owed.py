"""Owed by the government (#866): the two batched reads that tell a money-at-risk line how long
it has waited and which programme it belongs to. Through the tenant session (RLS applies)."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payments import IncentiveClaim
from app.models.scrip import Scrip


@dataclass(frozen=True)
class ClaimFact:
    id: uuid.UUID
    pack_code: str
    programme_code: str
    status: str
    declaration_date: date | None
    created_at: datetime


@dataclass(frozen=True)
class ScripFact:
    id: uuid.UUID
    status: str
    issued_on: date


class GovernmentOwedRepository:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def claim_facts(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, ClaimFact]:
        if not ids:
            return {}
        rows = await self._db.execute(
            select(
                IncentiveClaim.id,
                IncentiveClaim.pack_code,
                IncentiveClaim.programme_code,
                IncentiveClaim.status,
                IncentiveClaim.declaration_date,
                IncentiveClaim.created_at,
            ).where(IncentiveClaim.id.in_(list(ids)))
        )
        return {r.id: ClaimFact(*r) for r in rows}

    async def scrip_facts(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, ScripFact]:
        if not ids:
            return {}
        rows = await self._db.execute(
            select(Scrip.id, Scrip.status, Scrip.issued_on).where(Scrip.id.in_(list(ids)))
        )
        return {r.id: ScripFact(*r) for r in rows}
