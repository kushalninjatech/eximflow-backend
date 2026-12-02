"""Branches, plants, warehouses and offices of the company's entities (SET-05; ADR 0130 §6).

A location belongs to one legal entity, has an address and a time zone, and carries its own
registrations (company registrations with `location_id`, validated by the location's country
pack). Locations are archived, never deleted: refused while live registrations or open orders use
them (ADR 0074).
"""

from __future__ import annotations

import uuid
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError
from app.core.http import ensure_version
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.entity import Location
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.entity import LegalEntityRepository, LocationRepository
from app.schemas.entity import LocationCreate, LocationDetail, LocationRead, LocationUpdate
from app.schemas.pagination import Page
from app.services.company_service import registration_read
from app.services.entity_support import resolve_entity
from app.services.record_support import ensure_can_see_archived, ensure_no_dependents, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "location"


class LocationService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        locations: LocationRepository,
        entities: LegalEntityRepository,
        audit: AuditRepository,
        events: EventRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._locations = locations
        self._entities = entities
        self._audit = audit
        self._events = events
        self._permissions = permissions

    async def list(
        self,
        *,
        entity_id: uuid.UUID | None = None,
        kind: str | None = None,
        country: str | None = None,
        q: str | None = None,
        include_archived: bool = False,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[LocationRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._locations.search(
            entity_id=entity_id,
            kind=kind,
            country=country,
            q=q,
            include_archived=include_archived,
            cursor=cursor,
            limit=limit,
        )
        return Page(items=[self._read(r) for r in rows], next_cursor=next_cursor)

    async def get(self, location_id: uuid.UUID) -> LocationDetail:
        """Archived locations stay readable (orders that used them link here)."""
        location = await self._locations.get(location_id)
        if location is None:
            raise NotFoundError(copy.LOCATIONS["not_found"], context={"id": str(location_id)})
        return await self._detail(location)

    async def create(self, data: LocationCreate) -> LocationDetail:
        entity_id = await resolve_entity(self._entities, data.entity_id)
        await self._check_code(data.code, exclude=None)
        timezone = data.timezone
        if timezone is None:
            entity = await self._entities.get(entity_id)
            timezone = entity.timezone if entity is not None else "UTC"
        values = data.model_dump(exclude={"entity_id", "timezone"})
        location = await self._locations.add(
            Location(
                tenant_id=self._ctx.tenant_id,
                entity_id=entity_id,
                timezone=timezone,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        read = self._read(location)
        await self._log(
            location,
            AuditAction.CREATE,
            copy.LOCATIONS["created"].format(code=location.code),
            "location.created",
            changes_between({}, read.model_dump(mode="json"), fields=values),
        )
        return await self._detail(location)

    async def update(
        self, location_id: uuid.UUID, data: LocationUpdate, *, expected_version: int
    ) -> LocationDetail:
        location = await self._require(location_id, lock=True)
        ensure_version(expected_version, location.version)
        changes = data.model_dump(exclude_unset=True)
        if "code" in changes and changes["code"] != location.code:
            await self._check_code(changes["code"], exclude=location.id)
        before = self._read(location).model_dump(mode="json")
        for field, value in changes.items():
            setattr(location, field, value)
        location.version += 1
        location.updated_by = self._ctx.actor_id
        await self._locations.flush()
        await self._locations.refresh(location)
        diff = changes_between(before, self._read(location).model_dump(mode="json"), fields=changes)
        if diff:
            await self._log(
                location,
                AuditAction.UPDATE,
                copy.LOCATIONS["updated"].format(code=location.code),
                "location.updated",
                diff,
            )
        return await self._detail(location)

    async def archive(self, location_id: uuid.UUID, *, expected_version: int) -> None:
        location = await self._require(location_id, lock=True)
        ensure_version(expected_version, location.version)
        ensure_no_dependents(await self._locations.dependents(location.id))
        location.archived_at = clock.now()
        location.version += 1
        location.updated_by = self._ctx.actor_id
        await self._locations.flush()
        await self._log(
            location,
            AuditAction.ARCHIVE,
            copy.LOCATIONS["archived"].format(code=location.code),
            "location.archived",
            {"archived_at": {"from": None, "to": jsonable(location.archived_at)}},
        )

    # ---------------------------------------------------------------- helpers

    async def _check_code(self, code: str, *, exclude: uuid.UUID | None) -> None:
        if await self._locations.by_code(code, exclude=exclude) is not None:
            raise ConflictError(
                copy.LOCATIONS["code_taken"].format(code=code),
                details={"code": "location_code_taken"},
            )

    async def _require(self, location_id: uuid.UUID, *, lock: bool = False) -> Location:
        """The location; an archived one is read-only (409, ADR 0074 §4)."""
        location = await (
            self._locations.get_for_update(location_id)
            if lock
            else self._locations.get(location_id)
        )
        if location is None:
            raise NotFoundError(copy.LOCATIONS["not_found"], context={"id": str(location_id)})
        ensure_not_archived(location.archived_at)
        return location

    async def _detail(self, location: Location) -> LocationDetail:
        registrations = await self._locations.registrations(location.id)
        return LocationDetail(
            **self._read(location).model_dump(),
            registrations=[registration_read(r) for r in registrations],
        )

    @staticmethod
    def _read(location: Location) -> LocationRead:
        read = LocationRead.model_validate(location)
        read.kind_label = copy.LOCATION_KIND_LABELS.get(location.kind, location.kind)
        return read

    async def _log(
        self,
        location: Location,
        action: AuditAction,
        summary: str,
        event: str,
        changes: dict[str, Any] | None,
    ) -> None:
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=location.id,
            summary=summary[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=location.id,
            payload={
                "code": location.code,
                "kind": location.kind,
                "entity_id": str(location.entity_id),
            },
        )
