"""The workspace's own units, package types and places (SET-10; ADR 0255).

Entries sit beside the global reference lists and never shadow them: a code that is a standard
code of the kind is refused (409 `code_is_standard`). Archived, never deleted; versioned.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Mapping
from typing import Any

from app.core import clock, copy
from app.core.constants import AuditAction
from app.core.copy.master_lists_custom_package_types import MASTER_LISTS_CUSTOM_PACKAGE_TYPES
from app.core.copy.master_lists_custom_units import MASTER_LISTS_CUSTOM_UNITS
from app.core.copy.master_lists_in_use import MASTER_LISTS_IN_USE
from app.core.diff import changes_between
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    FieldError,
    NotFoundError,
    UnprocessableError,
)
from app.core.http import ensure_version
from app.core.master_list_constants import (
    KIND_FIELDS,
    PACKAGE_TYPE_CODE_MAX_LENGTH,
    REQUIRED_FIELDS,
    UNIT_CODE_MAX_LENGTH,
    EntryKind,
)
from app.core.permissions import Permission
from app.core.tenancy import TenantContext
from app.models.master_list import MasterListEntry
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.master_list import MasterListRepository, StandardCodeRepository
from app.repositories.master_list_usage import MasterListUsageRepository
from app.schemas.master_list import MasterEntryCreate, MasterEntryRead, MasterEntryUpdate
from app.schemas.pagination import Page
from app.services.record_support import ensure_can_see_archived, jsonable
from app.services.subject_access import ensure_not_archived

SUBJECT = "master_list_entry"
ALL_KIND_FIELDS = frozenset(f for fields in KIND_FIELDS.values() for f in fields)


def field_problems(kind: EntryKind, values: Mapping[str, Any]) -> builtins.list[FieldError]:
    """Pure rules: fields of other kinds must be null, the kind's required fields must be set."""
    label = copy.MASTER_LIST_KIND_LABELS[kind.value].lower()
    problems: builtins.list[FieldError] = []
    own = set(KIND_FIELDS[kind])
    for field in sorted(ALL_KIND_FIELDS - own):
        if values.get(field) is not None:
            problems.append(
                {
                    "loc": ["body", field],
                    "msg": copy.MASTER_LISTS["not_for_kind"].format(kind=label),
                    "type": "not_for_kind",
                }
            )
    for field in REQUIRED_FIELDS[kind]:
        if values.get(field) is None:
            problems.append(
                {
                    "loc": ["body", field],
                    "msg": copy.MASTER_LISTS["required"].format(kind=label),
                    "type": "required",
                }
            )
    return problems


def unit_code_problems(kind: EntryKind, code: str | None) -> builtins.list[FieldError]:
    """A custom unit code fits the `String(8)` unit columns of the records (#47)."""
    if kind is not EntryKind.UNIT or code is None or len(code) <= UNIT_CODE_MAX_LENGTH:
        return []
    return [
        {
            "loc": ["body", "code"],
            "msg": MASTER_LISTS_CUSTOM_UNITS["unit_code_too_long"].format(max=UNIT_CODE_MAX_LENGTH),
            "type": "unit_code_too_long",
        }
    ]


def package_type_code_problems(kind: EntryKind, code: str | None) -> builtins.list[FieldError]:
    """A custom package-type code fits the `String(8)` package-type columns (#894)."""
    if kind is not EntryKind.PACKAGE_TYPE or code is None:
        return []
    if len(code) <= PACKAGE_TYPE_CODE_MAX_LENGTH:
        return []
    msg = MASTER_LISTS_CUSTOM_PACKAGE_TYPES["package_type_code_too_long"]
    return [
        {
            "loc": ["body", "code"],
            "msg": msg.format(max=PACKAGE_TYPE_CODE_MAX_LENGTH),
            "type": "package_type_code_too_long",
        }
    ]


def code_length_problems(kind: EntryKind, code: str | None) -> builtins.list[FieldError]:
    return unit_code_problems(kind, code) + package_type_code_problems(kind, code)


UNIT_GUARDED_FIELDS = ("base_code", "factor_to_base", "unit_kind")


def _same(a: Any, b: Any) -> bool:
    return bool(getattr(a, "value", a) == getattr(b, "value", b))


def guarded_changes(kind: EntryKind, entry: Any, changes: Mapping[str, Any]) -> builtins.list[str]:
    """Pure rules: the changed fields that would silently alter records using the code (#896)."""
    fields = ("code", *(UNIT_GUARDED_FIELDS if kind is EntryKind.UNIT else ()))
    return sorted(f for f in fields if f in changes and not _same(getattr(entry, f), changes[f]))


def _raise_code(problems: builtins.list[FieldError]) -> None:
    if problems:
        raise UnprocessableError(
            problems[0]["msg"], details={"code": problems[0]["type"]}, errors=problems
        )


def _raise(problems: builtins.list[FieldError]) -> None:
    if problems:
        raise UnprocessableError(
            problems[0]["msg"],
            details={"code": "master_list_fields", "fields": [p["loc"][-1] for p in problems]},
            errors=problems,
        )


class MasterListService:
    def __init__(
        self,
        ctx: TenantContext,
        *,
        entries: MasterListRepository,
        standards: StandardCodeRepository,
        audit: AuditRepository,
        events: EventRepository,
        usage: MasterListUsageRepository,
        permissions: frozenset[Permission] = frozenset(),
    ) -> None:
        self._ctx = ctx
        self._entries = entries
        self._standards = standards
        self._audit = audit
        self._events = events
        self._usage = usage
        self._permissions = permissions

    async def list(
        self, kind: EntryKind, *, include_archived: bool, cursor: str | None, limit: int | None
    ) -> Page[MasterEntryRead]:
        ensure_can_see_archived(self._permissions, include_archived)
        rows, next_cursor = await self._entries.search(
            kind, include_archived=include_archived, cursor=cursor, limit=limit
        )
        return Page(
            items=[MasterEntryRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def create(self, kind: EntryKind, data: MasterEntryCreate) -> MasterEntryRead:
        values = data.model_dump(exclude_unset=False)
        _raise_code(code_length_problems(kind, values.get("code")))
        _raise(field_problems(kind, values))
        await self._check_references(kind, values)
        await self._check_code(kind, data.code, exclude=None)
        entry = await self._entries.add(
            MasterListEntry(
                tenant_id=self._ctx.tenant_id,
                kind=kind.value,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
                **values,
            )
        )
        await self._entries.refresh(entry)
        read = MasterEntryRead.model_validate(entry)
        await self._log(
            entry,
            AuditAction.CREATE,
            "created",
            "master_list.created",
            changes_between({}, read.model_dump(mode="json"), fields=values),
        )
        return read

    async def update(
        self,
        kind: EntryKind,
        entry_id: uuid.UUID,
        data: MasterEntryUpdate,
        *,
        expected_version: int,
    ) -> MasterEntryRead:
        entry = await self._require(kind, entry_id, lock=True)
        ensure_version(expected_version, entry.version)
        changes = data.model_dump(exclude_unset=True)
        _raise_code(code_length_problems(kind, changes.get("code")))
        merged = {
            f: getattr(entry, f) for f in (*ALL_KIND_FIELDS, "code", "name", "notes")
        } | changes
        _raise(field_problems(kind, merged))
        await self._check_references(kind, merged, only=changes.keys())
        if "code" in changes and changes["code"] != entry.code:
            await self._check_code(kind, changes["code"], exclude=entry.id)
        guarded = guarded_changes(kind, entry, changes)
        if guarded:
            count = await self._usage.count(kind, entry.code, include_master_data=True)
            if count:
                raise ConflictError(
                    MASTER_LISTS_IN_USE["in_use_edit"].format(count=count, code=entry.code),
                    details={"code": "in_use", "count": count, "fields": guarded},
                )
        if all(getattr(entry, f) == v for f, v in changes.items()):
            return MasterEntryRead.model_validate(entry)  # nothing changed: no version bump
        before = MasterEntryRead.model_validate(entry).model_dump(mode="json")
        for field, value in changes.items():
            setattr(entry, field, value)
        entry.version += 1
        entry.updated_by = self._ctx.actor_id
        await self._entries.flush()
        await self._entries.refresh(entry)
        read = MasterEntryRead.model_validate(entry)
        diff = changes_between(before, read.model_dump(mode="json"), fields=changes)
        if diff:
            await self._log(entry, AuditAction.UPDATE, "updated", "master_list.updated", diff)
        return read

    async def archive(self, kind: EntryKind, entry_id: uuid.UUID, *, expected_version: int) -> None:
        entry = await self._require(kind, entry_id, lock=True)
        ensure_version(expected_version, entry.version)
        count = await self._usage.count(kind, entry.code, include_master_data=False)
        if count:
            raise ConflictError(
                MASTER_LISTS_IN_USE["in_use"].format(count=count, code=entry.code),
                details={"code": "in_use", "count": count},
            )
        await self._set_archived(entry, clock.now())

    async def restore(self, kind: EntryKind, entry_id: uuid.UUID) -> MasterEntryRead:
        ensure_can_see_archived(self._permissions, True)
        entry = await self._get(kind, entry_id, lock=True)
        if entry.archived_at is None:
            raise BadRequestError(copy.ARCHIVE["not_archived"])
        await self._check_code(kind, entry.code, exclude=entry.id)
        await self._set_archived(entry, None)
        return MasterEntryRead.model_validate(entry)

    # ---------------------------------------------------------------- helpers

    async def _set_archived(self, entry: MasterListEntry, at: Any) -> None:
        before = jsonable(entry.archived_at)
        entry.archived_at = at
        entry.version += 1
        entry.updated_by = self._ctx.actor_id
        await self._entries.flush()
        await self._entries.refresh(entry)
        archived = at is not None
        await self._log(
            entry,
            AuditAction.ARCHIVE if archived else AuditAction.RESTORE,
            "archived" if archived else "restored",
            "master_list.archived" if archived else "master_list.restored",
            {"archived_at": {"from": before, "to": jsonable(at)}},
        )

    async def _check_code(self, kind: EntryKind, code: str, *, exclude: uuid.UUID | None) -> None:
        label = copy.MASTER_LIST_KIND_LABELS[kind.value].lower()
        if await self._standards.is_standard(kind, code):
            raise ConflictError(
                copy.MASTER_LISTS["code_is_standard"].format(code=code, kind=label),
                details={"code": "code_is_standard"},
            )
        if await self._entries.live_with_code(kind, code, exclude=exclude) is not None:
            raise ConflictError(
                copy.MASTER_LISTS["code_taken"].format(code=code, kind=label),
                details={"code": "code_taken"},
            )

    async def _check_references(
        self, kind: EntryKind, values: Mapping[str, Any], *, only: Any = None
    ) -> None:
        """Codes that must exist in the reference tables (422 naming the field)."""

        def touched(*fields: str) -> bool:
            return only is None or any(f in only for f in fields)

        problems: builtins.list[FieldError] = []

        def bad(field: str, key: str, code: str) -> None:
            problems.append(
                {
                    "loc": ["body", field],
                    "msg": copy.MASTER_LISTS[key].format(code=code),
                    "type": key,
                }
            )

        if kind is EntryKind.UNIT and touched("base_code", "unit_kind"):
            base_kind = await self._standards.unit_kind_of(values["base_code"])
            if base_kind is None or base_kind != str(
                getattr(values["unit_kind"], "value", values["unit_kind"])
            ):
                bad("base_code", "base_code", values["base_code"])
        if kind is EntryKind.PLACE:
            if touched("country_code") and not await self._standards.country_exists(
                values["country_code"]
            ):
                bad("country_code", "country_code", values["country_code"])
            port = values.get("nearest_port")
            if touched("nearest_port") and port and not await self._standards.port_exists(port):
                bad("nearest_port", "nearest_port", port)
        _raise(problems)

    async def _get(
        self, kind: EntryKind, entry_id: uuid.UUID, *, lock: bool = False
    ) -> MasterListEntry:
        entry = await self._entries.get_of_kind(entry_id, kind, lock=lock)
        if entry is None:
            raise NotFoundError(copy.MASTER_LISTS["not_found"], context={"id": str(entry_id)})
        return entry

    async def _require(
        self, kind: EntryKind, entry_id: uuid.UUID, *, lock: bool = False
    ) -> MasterListEntry:
        """The live entry; an archived one is read-only until restored."""
        entry = await self._get(kind, entry_id, lock=lock)
        ensure_not_archived(entry.archived_at)
        return entry

    async def _log(
        self,
        entry: MasterListEntry,
        action: AuditAction,
        key: str,
        event: str,
        changes: dict[str, Any] | None,
    ) -> None:
        label = copy.MASTER_LIST_KIND_LABELS[entry.kind]
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=entry.id,
            summary=copy.MASTER_LISTS[key].format(kind=label, code=entry.code)[:500],
            changes=changes,
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=SUBJECT,
            subject_id=entry.id,
            payload={"code": entry.code, "kind": entry.kind},
        )
