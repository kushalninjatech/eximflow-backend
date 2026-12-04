"""Ask for access (ST-03 "No access" state, #36).

A member who opens a page their role does not allow can ask the workspace's owners and admins for
access. It is a notification, not an approval and not a role change: the request is recorded as
the domain event `access.requested` (subject: the requester's membership) and a rule in
`notification_rules` tells every active owner and admin except the requester, under their
notification preferences. One request per requester and path per 24 hours: a repeat answers with
`already_requested` and notifies nobody.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from app.core import clock
from app.core.tenancy import TenantContext
from app.repositories.access_request import (
    EVENT_TYPE,
    SUBJECT_TYPE,
    AccessRequestRepository,
)
from app.repositories.activity import EventRepository
from app.repositories.records import MemberDirectory
from app.schemas.access_request import AccessRequestCreate, AccessRequestRead

DEDUPE_WINDOW = timedelta(hours=24)


class AccessRequestService:
    def __init__(
        self,
        ctx: TenantContext,
        requests: AccessRequestRepository,
        events: EventRepository,
        members: MemberDirectory,
        *,
        membership_id: uuid.UUID,
        requester_name: str | None = None,
    ) -> None:
        self._ctx = ctx
        self._requests = requests
        self._events = events
        self._members = members
        self._membership_id = membership_id
        self._requester_name = requester_name

    async def create(self, data: AccessRequestCreate) -> AccessRequestRead:
        await self._requests.lock(membership_id=self._membership_id, path=data.path)
        earlier = await self._requests.latest_since(
            membership_id=self._membership_id,
            path=data.path,
            since=clock.now() - DEDUPE_WINDOW,
        )
        if earlier is not None:
            return AccessRequestRead(
                requested_at=earlier.created_at, notified=0, already_requested=True
            )
        event = await self._events.append(
            self._ctx,
            type=EVENT_TYPE,
            subject_type=SUBJECT_TYPE,
            subject_id=self._membership_id,
            payload={
                "path": data.path,
                "what": data.what,
                "message": data.message,
                "requester_name": await self._name(),
            },
        )
        return AccessRequestRead(
            requested_at=event.created_at or clock.now(),
            notified=await self._requests.notified(event.id),
            already_requested=False,
        )

    async def _name(self) -> str:
        if self._requester_name:
            return self._requester_name
        actor = self._ctx.actor_id
        found = await self._members.by_ids([actor]) if actor else {}
        member = found.get(actor) if actor else None
        return member.full_name if member else ""
