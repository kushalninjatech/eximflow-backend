"""Playbooks: reusable task templates (ADR 0390, TSK-03).

Steps live inside the playbook as one JSONB array, edited and versioned as a unit. The server sets
every step id; an update keeps the id of a step that is sent with an existing one, gives new steps
fresh ids and drops the steps that are no longer sent. Archiving frees the name. Events carry the
name and step count; audit entries carry the field changes.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.playbook import Playbook
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.playbook import PlaybookRepository
from app.repositories.records import MemberDirectory
from app.schemas.pagination import Page
from app.schemas.playbooks import (
    OWNER,
    PlaybookCreate,
    PlaybookRead,
    PlaybookStepCreate,
    PlaybookStepWrite,
    PlaybookUpdate,
)
from app.services.record_support import ensure_can_see_archived

SUBJECT = "playbook"


def _unprocessable(code: str) -> UnprocessableError:
    return UnprocessableError(copy.PLAYBOOKS[code], details={"code": code})


def merge_steps(
    stored: Sequence[dict[str, Any]], sent: Sequence[PlaybookStepWrite]
) -> builtins.list[dict[str, Any]]:
    """The new step list: a step sent with the id of a stored step keeps it, any other step gets a
    fresh id (a client never picks an id), and stored steps that are not sent are gone."""
    known = {str(s["id"]) for s in stored}
    seen: set[uuid.UUID] = set()
    merged: builtins.list[dict[str, Any]] = []
    for step in sent:
        keep = step.id is not None and str(step.id) in known
        if keep:
            assert step.id is not None
            if step.id in seen:
                raise _unprocessable("step_id_repeated")
            seen.add(step.id)
        step_id = step.id if keep and step.id is not None else new_id()
        merged.append({"id": str(step_id), **step.model_dump(mode="json", exclude={"id"})})
    return merged


def new_steps(sent: Sequence[PlaybookStepCreate]) -> builtins.list[dict[str, Any]]:
    return [{"id": str(new_id()), **step.model_dump(mode="json")} for step in sent]


def _audited(playbook: Playbook) -> dict[str, Any]:
    return {
        "name": playbook.name,
        "description": playbook.description,
        "applies_to": playbook.applies_to,
        "steps": playbook.steps,
    }


class PlaybookService:
    def __init__(
        self,
        ctx: TenantContext,
        playbooks: PlaybookRepository,
        members: MemberDirectory,
        audit: AuditRepository,
        events: EventRepository,
        *,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._playbooks = playbooks
        self._members = members
        self._audit = audit
        self._events = events
        self._permissions = permissions

    # ================================================================ writes

    async def create(self, data: PlaybookCreate) -> PlaybookRead:
        await self._ensure_name_free(data.name)
        steps = new_steps(data.steps)
        await self._check_assignees(steps)
        playbook = await self._playbooks.add(
            Playbook(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                name=data.name,
                description=data.description,
                applies_to=data.applies_to,
                steps=steps,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._playbooks.refresh(playbook)
        await self._audit.record(
            self._ctx,
            action=AuditAction.CREATE,
            subject_type=SUBJECT,
            subject_id=playbook.id,
            summary=copy.PLAYBOOKS["created"].format(name=playbook.name)[:500],
            changes=changes_between({}, _audited(playbook)),
        )
        await self._event(playbook, "playbook.created")
        return PlaybookRead.model_validate(playbook)

    async def update(
        self, playbook_id: uuid.UUID, data: PlaybookUpdate, *, expected_version: int
    ) -> PlaybookRead:
        """Order of answers: 404, archived (409), then the version (ADR 0074)."""
        playbook = await self._get(playbook_id, lock=True)
        if playbook.archived_at is not None:
            raise ConflictError(copy.PLAYBOOKS["archived"], details={"code": "playbook_archived"})
        ensure_version(expected_version, playbook.version)
        sent = data.model_fields_set
        before = _audited(playbook)
        name = data.name if "name" in sent and data.name is not None else playbook.name
        if name.lower() != playbook.name.lower():
            await self._ensure_name_free(name, exclude=playbook.id)
        steps = playbook.steps
        if "steps" in sent and data.steps is not None:
            steps = merge_steps(playbook.steps, data.steps)
            await self._check_assignees(steps)
        description = data.description if "description" in sent else playbook.description
        applies_to = data.applies_to if "applies_to" in sent else playbook.applies_to
        after = {
            "name": name,
            "description": description,
            "applies_to": applies_to,
            "steps": steps,
        }
        changes = changes_between(before, after)
        if not changes:
            return PlaybookRead.model_validate(playbook)
        playbook.name = name
        playbook.description = description
        playbook.applies_to = applies_to
        playbook.steps = steps
        playbook.version += 1
        playbook.updated_by = self._ctx.actor_id
        await self._playbooks.flush()
        await self._playbooks.refresh(playbook)
        await self._audit.record(
            self._ctx,
            action=AuditAction.UPDATE,
            subject_type=SUBJECT,
            subject_id=playbook.id,
            summary=copy.PLAYBOOKS["updated"].format(name=playbook.name)[:500],
            changes=changes,
        )
        await self._event(playbook, "playbook.updated", fields=sorted(changes))
        return PlaybookRead.model_validate(playbook)

    async def archive(self, playbook_id: uuid.UUID, *, expected_version: int) -> None:
        """Archive, not delete (ADR 0074); an archived playbook is gone for this route (404)."""
        playbook = await self._get(playbook_id, lock=True)
        if playbook.archived_at is not None:
            raise NotFoundError(copy.PLAYBOOKS["not_found"])
        ensure_version(expected_version, playbook.version)
        playbook.archived_at = clock.now()
        playbook.version += 1
        playbook.updated_by = self._ctx.actor_id
        await self._playbooks.flush()
        await self._playbooks.refresh(playbook)
        await self._audit.record(
            self._ctx,
            action=AuditAction.ARCHIVE,
            subject_type=SUBJECT,
            subject_id=playbook.id,
            summary=copy.PLAYBOOKS["archived_summary"].format(name=playbook.name)[:500],
            changes={"archived_at": {"from": None, "to": playbook.archived_at.isoformat()}},
        )
        await self._event(playbook, "playbook.archived")

    # ================================================================ reads

    async def get(self, playbook_id: uuid.UUID) -> PlaybookRead:
        """Archived playbooks stay readable."""
        return PlaybookRead.model_validate(await self._get(playbook_id))

    async def list(
        self, *, include_archived: bool = False, cursor: str | None = None, limit: int | None = None
    ) -> Page[PlaybookRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._playbooks.search(
            include_archived=include_archived, cursor=cursor, limit=limit
        )
        return Page(items=[PlaybookRead.model_validate(r) for r in rows], next_cursor=next_cursor)

    # ================================================================ helpers

    async def _get(self, playbook_id: uuid.UUID, *, lock: bool = False) -> Playbook:
        playbook = await self._playbooks.get_one(playbook_id, lock=lock)
        if playbook is None:
            raise NotFoundError(copy.PLAYBOOKS["not_found"])
        return playbook

    async def _ensure_name_free(self, name: str, *, exclude: uuid.UUID | None = None) -> None:
        if await self._playbooks.name_taken(name, exclude=exclude):
            raise ConflictError(
                copy.PLAYBOOKS["name_taken"].format(name=name),
                details={"code": "playbook_name_taken"},
            )

    async def _check_assignees(self, steps: Sequence[dict[str, Any]]) -> None:
        """Every member id among the steps' assignees is an active member now (`"owner"` and
        `null` are resolved when the playbook is applied)."""
        wanted = {uuid.UUID(s["assignee"]) for s in steps if s["assignee"] not in (None, OWNER)}
        if wanted - set(await self._members.by_ids(sorted(wanted))):
            raise _unprocessable("assignee_not_member")

    async def _event(self, playbook: Playbook, type_: str, **extra: Any) -> None:
        await self._events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=playbook.id,
            payload={
                "label": copy.PLAYBOOK_EVENTS[type_],
                "name": playbook.name,
                "steps": len(playbook.steps),
                **extra,
            },
        )
