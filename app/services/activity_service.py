"""Read the audit log and the activity feed (domain events)."""

from __future__ import annotations

import uuid

from app.repositories.activity import AuditRepository, EventRepository
from app.schemas.activity import AuditEntryRead, EventRead
from app.schemas.pagination import Page


class ActivityService:
    def __init__(self, audit: AuditRepository, events: EventRepository) -> None:
        self._audit = audit
        self._events = events

    async def audit_log(
        self,
        *,
        subject_type: str | None = None,
        subject_id: uuid.UUID | None = None,
        actor_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[AuditEntryRead]:
        rows, next_cursor = await self._audit.search(
            subject_type=subject_type,
            subject_id=subject_id,
            actor_id=actor_id,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[AuditEntryRead.model_validate(r) for r in rows], next_cursor=next_cursor)

    async def feed(
        self,
        *,
        subject_type: str | None = None,
        subject_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[EventRead]:
        rows, next_cursor = await self._events.feed(
            subject_type=subject_type, subject_id=subject_id, cursor=cursor, limit=limit
        )
        return Page(items=[EventRead.model_validate(r) for r in rows], next_cursor=next_cursor)
