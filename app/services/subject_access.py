"""May this caller read or write the sub-resources of this record? (ADR 0075)

Order of checks, so nothing leaks: the role's permission for the kind of record first (403), then
existence in the caller's workspace (404: a record of another workspace is invisible under RLS,
exactly like a missing one), then, for writes, that the record is not archived (409).
A task's access is decided by the record it is on.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from app.core import copy
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import Permission
from app.core.subjects import SubjectType, readable_types, spec_for
from app.repositories.subjects import SubjectRepository, SubjectRow


@dataclass(frozen=True)
class Subject:
    type: SubjectType
    id: uuid.UUID
    ref: str | None
    title: str | None
    archived: bool

    @property
    def label(self) -> str:
        return self.ref or self.title or copy.RECORDS["untitled"]


def ensure_not_archived(archived_at: datetime | None) -> None:
    """Writes to an archived record, or to its sub-resources, are refused until it is restored
    (409; GET still returns it, ADR 0074 §4)."""
    if archived_at is not None:
        raise ConflictError(copy.RECORDS["subject_archived"], details={"code": "subject_archived"})


def _subject(row: SubjectRow) -> Subject:
    return Subject(row.type, row.id, row.ref, row.title, row.archived_at is not None)


class SubjectAccess:
    def __init__(self, permissions: frozenset[Permission], subjects: SubjectRepository) -> None:
        self._permissions = permissions
        self._subjects = subjects

    @property
    def permissions(self) -> frozenset[Permission]:
        return self._permissions

    def can(self, subject_type: SubjectType, *, write: bool = False) -> bool:
        spec = spec_for(subject_type)
        return (spec.write if write else spec.read) in self._permissions

    def readable(self) -> list[SubjectType]:
        return readable_types(self._permissions)

    def require_kind(self, subject_type: SubjectType, *, write: bool = False) -> None:
        if not self.can(subject_type, write=write):
            spec = spec_for(subject_type)
            raise PermissionDeniedError(
                copy.RECORDS["no_access"],
                context={
                    "subject_type": subject_type.value,
                    "permission": (spec.write if write else spec.read).value,
                },
            )

    async def require(
        self, subject_type: SubjectType, subject_id: uuid.UUID, *, write: bool = False
    ) -> Subject:
        """The subject, once the caller may read (or write) it; raises 403/404/409."""
        row = await self._resolve(subject_type, subject_id, write=write)
        if write:
            ensure_not_archived(row.archived_at)
        return _subject(row)

    async def _resolve(
        self, subject_type: SubjectType, subject_id: uuid.UUID, *, write: bool
    ) -> SubjectRow:
        spec = spec_for(subject_type)
        if not spec.inherits_access:
            self.require_kind(subject_type, write=write)
        row = await self._subjects.get(subject_type, subject_id)
        if row is None:
            raise NotFoundError(
                copy.RECORDS["subject_not_found"],
                context={"subject_type": subject_type.value, "subject_id": str(subject_id)},
            )
        if spec.inherits_access and row.parent is not None:
            await self._resolve(SubjectType(row.parent[0]), row.parent[1], write=write)
        return row

    async def visible(
        self, pairs: Iterable[tuple[SubjectType, uuid.UUID]]
    ) -> dict[tuple[SubjectType, uuid.UUID], Subject]:
        """The records of `pairs` this caller may read, with their labels (one query per kind)."""
        wanted = [(t, i) for t, i in pairs if t is SubjectType.TASK or self.can(t)]
        rows = await self._subjects.describe(wanted)
        out = {key: _subject(row) for key, row in rows.items() if key[0] is not SubjectType.TASK}
        tasks = {key: row for key, row in rows.items() if key[0] is SubjectType.TASK}
        for key, row in tasks.items():
            if row.parent is not None and self.can(SubjectType(row.parent[0])):
                out[key] = _subject(row)
        return out
