"""UUIDv7 ids: time-ordered, globally unique (tenants can move cells, ADR 0003)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import uuid_utils


def new_id() -> uuid.UUID:
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)


def uuid7_time(value: uuid.UUID) -> datetime | None:
    """The creation time embedded in a UUIDv7 (millisecond precision); None for other versions."""
    if value.version != 7:
        return None
    millis = value.int >> 80
    return datetime.fromtimestamp(millis / 1000, tz=UTC)
