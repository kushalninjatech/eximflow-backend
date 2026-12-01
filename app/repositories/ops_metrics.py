"""Cell-wide operational counts for metrics (ADR 0066). Calls the scheduler-owned SECURITY DEFINER
functions from migration 0031: they return counts and a lag, never row contents, so a system
session (no tenant) can read them without crossing RLS."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class OpsMetricsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def outbox_status_counts(self) -> dict[str, int]:
        rows = await self.db.execute(text("SELECT status, items FROM ops_outbox_status_counts()"))
        return {str(r.status): int(r.items) for r in rows}

    async def timer_lag_seconds(self, now: datetime) -> float:
        value = await self.db.scalar(text("SELECT ops_timer_lag_seconds(:at)"), {"at": now})
        return float(value or 0.0)
