"""Access requests data access (#36): they are domain events, so this reads events and the
notifications a request produced. Tenant-scoped through RLS."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, text

from app.models.audit import DomainEvent
from app.models.notification import Notification
from app.repositories.base import BaseRepository

EVENT_TYPE = "access.requested"
SUBJECT_TYPE = "membership"


class AccessRequestRepository(BaseRepository[DomainEvent]):
    model = DomainEvent

    async def lock(self, *, membership_id: uuid.UUID, path: str) -> None:
        """Serialise concurrent requests by one member for one path until the transaction ends,
        so a double-click cannot pass the repeat check twice."""
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"access_request:{membership_id}:{path}"},
        )

    async def latest_since(
        self, *, membership_id: uuid.UUID, path: str, since: datetime
    ) -> DomainEvent | None:
        """The requester's newest request for `path` made at or after `since`."""
        stmt = (
            select(DomainEvent)
            .where(
                DomainEvent.type == EVENT_TYPE,
                DomainEvent.subject_type == SUBJECT_TYPE,
                DomainEvent.subject_id == membership_id,
                DomainEvent.created_at >= since,
                DomainEvent.payload["path"].as_string() == path,
            )
            .order_by(DomainEvent.created_at.desc(), DomainEvent.id.desc())
            .limit(1)
        )
        return (await self.db.execute(stmt)).scalars().first()

    async def notified(self, event_id: uuid.UUID) -> int:
        """How many notifications the event produced (in-app or email-only)."""
        stmt = select(func.count()).where(Notification.source_event_id == event_id)
        return int((await self.db.execute(stmt)).scalar_one())
