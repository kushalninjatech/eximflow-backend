"""#883 bank advice chase: the Collections desk's batched reads of the company accounts payments
landed in and the bank parties behind them (one `IN (…)` statement each, ADR 0456 "Bank advice
chase (#883)")."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.company import CompanyBankAccount
from app.models.party import Party


class BankAdviceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def accounts(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, CompanyBankAccount]:
        """The company accounts with these ids (archived ones too: a payment stays where it
        landed)."""
        if not ids:
            return {}
        stmt = select(CompanyBankAccount).where(CompanyBankAccount.id.in_(sorted(ids)))
        return {a.id: a for a in (await self.db.execute(stmt)).scalars()}

    async def live_parties(self, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Party]:
        """The parties with these ids that are not archived (the caller checks role and
        activity)."""
        if not ids:
            return {}
        stmt = select(Party).where(Party.id.in_(sorted(ids)), Party.archived_at.is_(None))
        return {p.id: p for p in (await self.db.execute(stmt)).scalars()}
