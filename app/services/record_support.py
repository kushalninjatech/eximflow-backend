"""Small helpers shared by the record framework services and the modules that archive records
(ADRs 0074, 0075)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from app.core import copy
from app.core.exceptions import ConflictError, PermissionDeniedError
from app.core.permissions import Permission
from app.repositories.archive import Dependents
from app.schemas.records import DependentsRead, SubjectRefRead
from app.services.subject_access import Subject


def subject_ref(subject: Subject | None) -> SubjectRefRead | None:
    if subject is None:
        return None
    return SubjectRefRead(
        type=subject.type,
        id=subject.id,
        label=subject.label,
        type_label=copy.SUBJECT_LABELS.get(subject.type.value, subject.type.value),
    )


def ensure_can_see_archived(permissions: frozenset[Permission], include_archived: bool) -> None:
    """`?include_archived=true` is for workspace admins (owners and admins)."""
    if include_archived and Permission.RECORDS_ARCHIVED not in permissions:
        raise PermissionDeniedError(
            copy.ARCHIVE["admins_only"],
            context={"permission": Permission.RECORDS_ARCHIVED.value},
        )


def ensure_no_dependents(dependents: Sequence[Dependents], *, message: str | None = None) -> None:
    """409 listing the open work that still uses the record (W-04 shows it). `message` replaces
    the generic copy when the blocker isn't open work (e.g. parties' default payment term)."""
    if not dependents:
        return
    raise ConflictError(
        message or copy.ARCHIVE["blocked"],
        details={
            "code": "has_dependents",
            "dependents": [
                DependentsRead(
                    subject_type=d.subject_type,
                    label=copy.SUBJECT_LABELS.get(d.subject_type.value, d.subject_type.value),
                    count=d.count,
                    refs=d.refs,
                ).model_dump(mode="json")
                for d in dependents
            ],
        },
    )


def jsonable(value: object) -> object:
    """A column value as it appears in an audit change (JSON-safe, exact)."""
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value
