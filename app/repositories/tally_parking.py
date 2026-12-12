"""Reads for Tally results parked while a workspace was held (#747, ADR 0761)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select

from app.core.constants import TimerStatus
from app.core.tally_constants import TallyTimer
from app.models.outbox import Timer
from app.repositories.base import BaseRepository


class ParkedResultRepository(BaseRepository[Timer]):
    model = Timer

    async def any_pending(self) -> bool:
        """A parked result of this workspace (RLS scopes the read) still waits for its timer.
        A parked result whose timer was dead-lettered (status `parked`) no longer counts, so
        leasing resumes; a person sees the dead letter in the timer list (ADR 0042)."""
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

    async def rearm_finished(
        self, job_id: uuid.UUID, *, due_at: datetime, payload: dict[str, Any]
    ) -> bool:
        """Bring a finished parked timer of the job (fired after its result was dropped as stale,
        dead-lettered or cancelled) back to pending with the new payload. False when the job has
        no parked timer at all, so the caller schedules one."""
        stmt = select(Timer).where(Timer.dedupe_key == f"{TallyTimer.PARKED_RESULT.value}:{job_id}")
        existing = (await self.db.execute(stmt)).scalar_one_or_none()
        if existing is None:
            return False
        existing.status = TimerStatus.PENDING.value
        existing.due_at = due_at
        existing.payload = payload
        existing.fired_at = None
        existing.attempts = 0
        existing.last_error = None
        await self.db.flush()
        return True
