"""Usage limits (#717, ADR 0763): the workspace's overrides (RLS) and the effective value of
every key (override, else the platform default from `platform_settings`)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ai_usage import METERS, AllowanceBehaviour, Meter
from app.core.usage_limits import (
    LIMIT_KEYS,
    USAGE_LIMITS_KEY,
    EffectiveAllowance,
    EffectiveLimit,
    LimitMode,
    UsageLimit,
    defaults_from_setting,
    effective_limit,
    resolve_allowance,
)
from app.models.ai_usage import AIUsageAllowance
from app.models.usage_limit import WorkspaceUsageLimit
from app.repositories.platform_settings import PlatformSettingsRepository


def limit_of(row: WorkspaceUsageLimit) -> UsageLimit:
    return UsageLimit(row.limit_value, LimitMode(row.mode))


class UsageLimitRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.db = session

    async def defaults(self) -> dict[str, UsageLimit]:
        """The platform defaults (no row = every key unlimited)."""
        return defaults_from_setting(
            await PlatformSettingsRepository(self.db).get_json(USAGE_LIMITS_KEY)
        )

    async def overrides(self, *, lock: bool = False) -> dict[str, WorkspaceUsageLimit]:
        stmt = select(WorkspaceUsageLimit)
        if lock:
            stmt = stmt.with_for_update()
        return {r.key: r for r in (await self.db.execute(stmt)).scalars()}

    async def effective(self) -> dict[str, EffectiveLimit]:
        """Every key's effective limit for this workspace (all ten keys present)."""
        defaults = await self.defaults()
        rows = await self.overrides()
        return {
            key: effective_limit(limit_of(rows[key]) if key in rows else None, defaults.get(key))
            for key in LIMIT_KEYS
        }

    async def upsert(
        self,
        tenant_id: uuid.UUID,
        key: str,
        item: UsageLimit,
        note: str | None,
        user_id: uuid.UUID | None,
    ) -> WorkspaceUsageLimit:
        row = (await self.overrides(lock=True)).get(key)
        if row is None:
            row = WorkspaceUsageLimit(tenant_id=tenant_id, key=key)
            self.db.add(row)
        row.limit_value = item.limit
        row.mode = item.mode.value
        row.note = note
        row.updated_by = user_id
        await self.db.flush()
        return row

    async def delete(self, key: str) -> bool:
        res = await self.db.execute(
            delete(WorkspaceUsageLimit).where(WorkspaceUsageLimit.key == key)
        )
        return bool(res.rowcount)  # type: ignore[attr-defined]


async def effective_allowances(
    limits: UsageLimitRepository | None, rows: Sequence[AIUsageAllowance]
) -> dict[Meter, EffectiveAllowance]:
    """Every meter's cap as it applies to this workspace (`resolve_allowance`): operator
    override, plan (an allowance row), platform default. Without `limits` only the rows count."""
    defaults = await limits.defaults() if limits is not None else {}
    overrides = await limits.overrides() if limits is not None else {}
    by_meter = {a.meter: a for a in rows}
    out: dict[Meter, EffectiveAllowance] = {}
    for meter in METERS:
        row = by_meter.get(meter.value)
        o = overrides.get(meter.value)
        out[meter] = resolve_allowance(
            row.included_quantity if row is not None else None,
            AllowanceBehaviour(row.behaviour) if row is not None else None,
            limit_of(o) if o is not None else None,
            defaults.get(meter.value),
        )
    return out
