"""Reads for Tally results parked while a workspace was held (#747, ADR 0761)."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.constants import TimerStatus
from app.core.tally_constants import TallyTimer
from app.models.outbox import Timer
from app.repositories.base import BaseRepository


class ParkedResultRepository(BaseRepository[Timer]):
    model = Timer

    async def any_pending(self) -> bool:
        """A parked result of this workspace (RLS scopes the read) still waits for its timer."""
        stmt = (
            select(Timer.id)
            .where(
                Timer.kind == TallyTimer.PARKED_RESULT.value,
                Timer.status == TimerStatus.PENDING.value,
            )
            .limit(1)
        )
        return (await self.db.execute(stmt)).first() is not None

    async def pending_for_job(self, job_id: uuid.UUID) -> Timer | None:
        stmt = select(Timer).where(
            Timer.dedupe_key == f"{TallyTimer.PARKED_RESULT.value}:{job_id}",
            Timer.status == TimerStatus.PENDING.value,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()
