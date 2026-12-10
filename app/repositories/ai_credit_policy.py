"""A workspace's AI credit policy override (#741, ADR 0760) and operator rate-card rows. RLS
scopes `ai_credit_policy_overrides` to the session's tenant."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_usage import Meter
from app.core.ids import new_id
from app.models.ai_credit_policy import AICreditPolicyOverride
from app.models.ai_credits import AICreditRate

UNIQUE_VIOLATION = "23505"
CHECK_VIOLATION = "23514"


class OverrideExistsError(Exception):
    """A concurrent writer created the workspace's override first."""


class DuplicateRateError(Exception):
    """A rate for this meter already starts at that instant."""


class RetroactiveRateError(Exception):
    """The database refused a rate starting in the past (trigger `ai_credit_rates_not_retroactive`)."""


class AICreditPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.db = session

    async def override(self, *, lock: bool = False) -> AICreditPolicyOverride | None:
        """This workspace's override (RLS), None when it inherits everything."""
        stmt = select(AICreditPolicyOverride).limit(1)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def upsert(self, row: AICreditPolicyOverride) -> AICreditPolicyOverride:
        """Create the override (`row` new) or save changes to the loaded one. A create that loses
        a race to a concurrent one raises `OverrideExistsError`."""
        if row in self.db:
            await self.db.flush()
            return row
        result = await self.db.execute(
            insert(AICreditPolicyOverride)
            .values(
                id=row.id or new_id(),
                tenant_id=row.tenant_id,
                monthly_grant=row.monthly_grant,
                rollover=row.rollover,
                at_zero=row.at_zero,
                runaway_multiple=row.runaway_multiple,
                low_ratio=row.low_ratio,
                note=row.note,
                updated_by=row.updated_by,
                version=1,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id"])
            .returning(AICreditPolicyOverride.id)
        )
        if result.scalar_one_or_none() is None:
            raise OverrideExistsError
        created = await self.override(lock=True)
        assert created is not None  # just inserted (same tenant, RLS)
        await self.db.refresh(created)
        return created

    async def delete(self) -> None:
        await self.db.execute(delete(AICreditPolicyOverride))

    # ------------------------------------------------------------ the rate card

    async def add_rate(
        self, meter: Meter, credits_per_unit: Decimal, effective_from: datetime, note: str
    ) -> AICreditRate:
        row = AICreditRate(
            meter=meter.value,
            credits_per_unit=credits_per_unit,
            effective_from=effective_from,
            note=note,
        )
        try:
            async with self.db.begin_nested():
                self.db.add(row)
                await self.db.flush()
        except IntegrityError as exc:
            state = getattr(getattr(exc.orig, "__cause__", None), "sqlstate", None)
            if state == UNIQUE_VIOLATION:
                raise DuplicateRateError from exc
            if state == CHECK_VIOLATION:
                raise RetroactiveRateError from exc
            raise
        await self.db.refresh(row)
        return row
