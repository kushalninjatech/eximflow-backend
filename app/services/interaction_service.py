"""Interactions: log a call, meeting, visit or follow-up on any record (ENQ-05, INB-05)."""

from __future__ import annotations

import uuid
from datetime import timedelta

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.exceptions import BadRequestError
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.interaction import Interaction
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.party import ContactRepository
from app.repositories.records import InteractionRepository
from app.schemas.pagination import Page
from app.schemas.records import InteractionCreate, InteractionRead
from app.services.subject_access import SubjectAccess

# Clocks drift and people log a meeting that starts in a minute; a week ahead is a typo.
FUTURE_SLACK = timedelta(days=1)


class InteractionService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        interactions: InteractionRepository,
        contacts: ContactRepository,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._interactions = interactions
        self._contacts = contacts
        self._audit = audit
        self._events = events

    async def list(
        self,
        subject_type: SubjectType,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> Page[InteractionRead]:
        await self._access.require(subject_type, subject_id)
        rows, next_cursor = await self._interactions.for_subject(
            subject_type.value, subject_id, cursor=cursor, limit=limit
        )
        return Page(
            items=[InteractionRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def log(self, data: InteractionCreate) -> InteractionRead:
        await self._access.require(data.subject_type, data.subject_id, write=True)
        if data.occurred_at > clock.now() + FUTURE_SLACK:
            raise BadRequestError(copy.INTERACTIONS["future"])
        if data.contact_id is not None:
            contact = await self._contacts.get(data.contact_id)
            if contact is None or contact.archived_at is not None:
                raise BadRequestError(copy.INTERACTIONS["contact_not_found"])
        row = await self._interactions.add(
            Interaction(
                tenant_id=self._ctx.tenant_id,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **{
                    **data.model_dump(),
                    "subject_type": data.subject_type.value,
                    "kind": data.kind.value,
                    "direction": data.direction.value,
                },
            )
        )
        await self._interactions.refresh(row)
        read = InteractionRead.model_validate(row)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            summary=copy.RECORD_EVENT_LINES["interaction.logged"].format(
                kind_label=read.kind_label
            ),
            changes={"interaction": {"from": None, "to": str(row.id)}},
        )
        await self._events.append(
            self._ctx,
            type="interaction.logged",
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            payload={
                "interaction_id": str(row.id),
                "kind": row.kind,
                "kind_label": read.kind_label,
                "occurred_at": row.occurred_at.isoformat(),
            },
        )
        return read
