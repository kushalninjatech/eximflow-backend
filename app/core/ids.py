"""UUIDv7 ids: time-ordered, globally unique (tenants can move cells, ADR 0003)."""

from __future__ import annotations

import uuid

import uuid_utils


def new_id() -> uuid.UUID:
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)
