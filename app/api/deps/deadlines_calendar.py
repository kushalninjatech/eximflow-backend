"""#41 deadlines calendar (CAL-01)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_subject_access
from app.repositories.deadline_calendar import DeadlineCalendarRepository
from app.services.deadline_calendar_service import DeadlineCalendarService
from app.services.subject_access import SubjectAccess


def get_deadline_calendar_service(
    db: AsyncSession = DB, access: SubjectAccess = Depends(get_subject_access)
) -> DeadlineCalendarService:
    return DeadlineCalendarService(DeadlineCalendarRepository(db), access)
