"""Holiday overrides (#35). Reads run under the tenant's RLS session."""

from __future__ import annotations

import builtins
import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.calendar import HolidayOverride
from app.repositories.base import BaseRepository


class HolidayOverrideRepository(BaseRepository[HolidayOverride]):
    model = HolidayOverride

    async def add_live(self, row: HolidayOverride) -> HolidayOverride | None:
        """Insert; None when another request just took the same live slot (the unique index)."""
        try:
            async with self.db.begin_nested():
                return await self.add(row)
        except IntegrityError as error:
            if "uq_holiday_overrides_live" not in str(error.orig):
                raise
            return None

    async def get_live(
        self, override_id: uuid.UUID, *, lock: bool = False
    ) -> HolidayOverride | None:
        stmt = select(HolidayOverride).where(
            HolidayOverride.id == override_id, HolidayOverride.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def live_for(
        self, country: str, *, start: date | None = None, end: date | None = None
    ) -> builtins.list[HolidayOverride]:
        """Live overrides of one country (every subdivision), optionally within [start, end]."""
        stmt = select(HolidayOverride).where(
            HolidayOverride.country == country, HolidayOverride.archived_at.is_(None)
        )
        if start is not None:
            stmt = stmt.where(HolidayOverride.day >= start)
        if end is not None:
            stmt = stmt.where(HolidayOverride.day <= end)
        rows = await self.db.execute(stmt.order_by(HolidayOverride.day, HolidayOverride.id))
        return list(rows.scalars())

    async def find_live(
        self, country: str, subdivision: str | None, day: date
    ) -> HolidayOverride | None:
        stmt = select(HolidayOverride).where(
            HolidayOverride.country == country,
            func.coalesce(HolidayOverride.subdivision, "") == (subdivision or ""),
            HolidayOverride.day == day,
            HolidayOverride.archived_at.is_(None),
        )
        return (await self.db.execute(stmt.limit(1))).scalar_one_or_none()
