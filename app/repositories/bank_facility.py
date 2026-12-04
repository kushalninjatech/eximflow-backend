"""Data access for bank facilities and their drawdowns (ADR 0391). Tenant-scoped by RLS and, for
members limited to some legal entities, entity-scoped (the facility is entity data; drawdowns are
reached through it). A page of facilities loads its drawdowns in one query."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import func, select

from app.core.money_constants import OPEN_DRAWDOWN_STATUSES
from app.models.bank_facility import BankFacility, FacilityDrawdown
from app.repositories.base import BaseRepository

_OPEN = [s.value for s in OPEN_DRAWDOWN_STATUSES]


class BankFacilityRepository(BaseRepository[BankFacility]):
    model = BankFacility

    async def get_one(self, facility_id: uuid.UUID, *, lock: bool = False) -> BankFacility | None:
        """A facility, archived ones included (they stay readable)."""
        stmt = select(BankFacility).where(BankFacility.id == facility_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        bank_id: uuid.UUID | None,
        kind: str | None,
        include_archived: bool,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[BankFacility], str | None]:
        stmt = select(BankFacility)
        if not include_archived:
            stmt = stmt.where(BankFacility.archived_at.is_(None))
        if bank_id is not None:
            stmt = stmt.where(BankFacility.bank_id == bank_id)
        if kind is not None:
            stmt = stmt.where(BankFacility.kind == kind)
        return await self.page(
            stmt,
            sort=[BankFacility.created_at, BankFacility.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- drawdowns

    async def add_drawdown(self, drawdown: FacilityDrawdown) -> FacilityDrawdown:
        self.db.add(drawdown)
        await self.db.flush()
        return drawdown

    async def drawdown(
        self, facility_id: uuid.UUID, drawdown_id: uuid.UUID, *, lock: bool = False
    ) -> FacilityDrawdown | None:
        stmt = select(FacilityDrawdown).where(
            FacilityDrawdown.id == drawdown_id, FacilityDrawdown.facility_id == facility_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def drawdown_by_id(
        self, drawdown_id: uuid.UUID, *, lock: bool = False
    ) -> FacilityDrawdown | None:
        stmt = select(FacilityDrawdown).where(FacilityDrawdown.id == drawdown_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def drawdowns(
        self, facility_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[FacilityDrawdown]]:
        """Every drawdown (repaid ones included), oldest first."""
        out: dict[uuid.UUID, builtins.list[FacilityDrawdown]] = defaultdict(list)
        if not facility_ids:
            return out
        stmt = (
            select(FacilityDrawdown)
            .where(FacilityDrawdown.facility_id.in_(facility_ids))
            .order_by(FacilityDrawdown.drawn_on, FacilityDrawdown.created_at, FacilityDrawdown.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.facility_id].append(row)
        return out

    async def drawn_total(self, facility_id: uuid.UUID) -> Decimal:
        """What is still drawn: outstanding and overdue drawdowns."""
        stmt = select(func.coalesce(func.sum(FacilityDrawdown.amount), 0)).where(
            FacilityDrawdown.facility_id == facility_id, FacilityDrawdown.status.in_(_OPEN)
        )
        return Decimal((await self.db.execute(stmt)).scalar_one())
