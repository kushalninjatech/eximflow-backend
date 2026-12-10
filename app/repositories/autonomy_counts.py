"""Counts of automatic approvals for the daily caps and the anomaly hold (#590, ADR 0210 §5.1-5.2,
ADR 0459 "Part 2b"). Read-only, tenant-scoped through RLS.

An approval is automatic when a policy decided it and no person did (`autonomy_policy_id IS NOT
NULL AND decided_by IS NULL`). It counts on the day of its `created_at`, whatever its status:
undone and reported items count too. The queries filter on `tenant_id` (RLS) and `created_at`, so
they ride the existing `ix_approvals_automation`; no index of their own. The caps are
workspace-wide, so the counts ignore a restricted caller's entity scope (#631).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, and_, case, func, select, text

from app.models.approval import Approval
from app.repositories.base import BaseRepository


def _automatic() -> ColumnElement[bool]:
    return and_(Approval.autonomy_policy_id.is_not(None), Approval.decided_by.is_(None))


class AutonomyCountRepository(BaseRepository[Approval]):
    model = Approval

    async def lock(self, tenant_id: uuid.UUID) -> None:
        """Serialise the cap checks of one workspace until the transaction ends, so two
        concurrent proposals cannot both take the last slot."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"autonomy_caps:{tenant_id}"},
        )

    async def automatic_today(self, since: datetime, policy_id: uuid.UUID) -> tuple[int, int]:
        """(this policy's, the workspace's) automatic approvals created at or after `since`."""
        stmt = select(
            func.count(case((Approval.autonomy_policy_id == policy_id, 1))),
            func.count(),
        ).where(_automatic(), Approval.created_at >= since)
        row = (await self.db.execute(stmt.execution_options(entity_scope=False))).one()
        return int(row[0]), int(row[1])

    async def automatic_by_local_day(self, tz: str, from_: datetime, to: datetime) -> list[int]:
        """Automatic approvals per local day (in time zone `tz`) created in [from_, to), oldest
        day first. Days without any are left out (they are not active days)."""
        day = func.date_trunc("day", func.timezone(tz, Approval.created_at)).label("day")
        days = (
            select(day)
            .where(_automatic(), Approval.created_at >= from_, Approval.created_at < to)
            .subquery()
        )
        stmt = (
            select(func.count())
            .select_from(days)
            .group_by(days.c.day)
            .order_by(days.c.day)
            .execution_options(entity_scope=False)
        )
        return [int(n) for n in (await self.db.execute(stmt)).scalars()]
