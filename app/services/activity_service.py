"""Read the audit log and the activity feed (domain events)."""

from __future__ import annotations

import uuid

from app.core.access_policy import redact_changes
from app.core.exceptions import PermissionDeniedError
from app.core.permissions import Permission
from app.core.subjects import SubjectType
from app.repositories.activity import AuditRepository, EventRepository
from app.schemas.activity import AuditEntryRead, EventRead
from app.schemas.pagination import Page
from app.services.subject_access import SubjectAccess


def _subject_kind(value: str | None) -> SubjectType | None:
    try:
        return SubjectType(value) if value else None
    except ValueError:
        return None


class ActivityService:
    def __init__(
        self,
        audit: AuditRepository,
        events: EventRepository,
        access: SubjectAccess | None = None,
    ) -> None:
        self._audit = audit
        self._events = events
        self._access = access

    async def history(
        self,
        *,
        subject_type: str | None = None,
        subject_id: uuid.UUID | None = None,
        actor_id: uuid.UUID | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[AuditEntryRead]:
        """The audit log. One record's history (W-06) is open to whoever may read that record;
        the whole workspace's log needs `audit:read`."""
        kind = _subject_kind(subject_type)
        if self._access is not None:
            if kind is not None and subject_id is not None:
                await self._access.require(kind, subject_id)
            elif Permission.AUDIT_READ not in self._access.permissions:
                raise PermissionDeniedError(
                    "You don't have permission to do that.",
                    context={"permission": Permission.AUDIT_READ.value},
                )
        return await self.audit_log(
            subject_type=subject_type,
            subject_id=subject_id,
            actor_id=actor_id,
            cursor=cursor,
            limit=limit,
        )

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
        items = [AuditEntryRead.model_validate(r) for r in rows]
        if self._access is not None:
            # Costs, margins and suppliers in old -> new values follow the caller's field policy
            # (ADR 0145), in a record's history and in the workspace-wide log alike.
            policy = self._access.policy
            items = [
                AuditEntryRead.model_validate(
                    {
                        **e.model_dump(exclude={"diffs"}),
                        "changes": redact_changes(policy, e.subject_type, e.changes),
                    }
                )
                for e in items
            ]
        return Page(items=items, next_cursor=next_cursor)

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
