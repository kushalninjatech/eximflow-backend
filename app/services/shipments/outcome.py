"""What applying one proposal did: the event, its payload, the audit changes and the row it
created or changed. Shared by the coordinator and its execution handlers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any


@dataclass
class Outcome:
    event: str
    payload: dict[str, Any] = field(default_factory=dict)
    changes: dict[str, Any] = field(default_factory=dict)
    subject_id: uuid.UUID | None = None
    changed: bool = True


UNCHANGED = Outcome(event="", changed=False)


def unchanged(subject_id: uuid.UUID | None = None) -> Outcome:
    return Outcome(event="", changed=False, subject_id=subject_id)


def jsonable(value: Any) -> Any:
    """Comparable, JSON-safe form of a column value for audit diffs."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, list):
        return [jsonable(v) for v in value]
    return value


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None
