"""Opaque keyset cursors. A cursor encodes the sort-key values of the last row of a page.

Values are type-tagged so they decode back to the same Python types (datetime, UUID, Decimal, ...),
which keyset comparisons in SQL need. Clients must treat cursors as opaque strings.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.core.exceptions import BadRequestError

CursorValue = str | int | bool | datetime | date | uuid.UUID | Decimal | None

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _tag(value: CursorValue) -> list[object]:
    # bool before int: bool is a subclass of int.
    if value is None:
        return ["n", None]
    if isinstance(value, bool):
        return ["b", value]
    if isinstance(value, int):
        return ["i", value]
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("cursor datetimes must be timezone-aware")
        return ["d", value.isoformat()]
    if isinstance(value, date):  # after datetime: a datetime is also a date
        return ["D", value.isoformat()]
    if isinstance(value, uuid.UUID):
        return ["u", str(value)]
    if isinstance(value, Decimal):
        return ["m", str(value)]
    if isinstance(value, str):
        return ["s", value]
    raise TypeError(f"unsupported cursor value type: {type(value).__name__}")


def _untag(item: object) -> CursorValue:
    if not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str):
        raise ValueError("malformed cursor item")
    kind, raw = item
    match kind:
        case "n":
            return None
        case "b" if isinstance(raw, bool):
            return raw
        case "i" if isinstance(raw, int) and not isinstance(raw, bool):
            return raw
        case "d" if isinstance(raw, str):
            parsed = datetime.fromisoformat(raw)
            if parsed.tzinfo is None:
                raise ValueError("naive datetime in cursor")
            return parsed
        case "D" if isinstance(raw, str):
            return date.fromisoformat(raw)
        case "u" if isinstance(raw, str):
            return uuid.UUID(raw)
        case "m" if isinstance(raw, str):
            return Decimal(raw)
        case "s" if isinstance(raw, str):
            return raw
    raise ValueError(f"bad cursor item kind {kind!r}")


def encode_cursor(values: tuple[CursorValue, ...]) -> str:
    payload = json.dumps([_tag(v) for v in values], separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, *, arity: int) -> tuple[CursorValue, ...]:
    """Decode a cursor that must carry exactly `arity` sort values. Raises `BadRequestError`."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        items = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if not isinstance(items, list) or len(items) != arity:
            raise ValueError("wrong cursor arity")
        return tuple(_untag(i) for i in items)
    except (ValueError, TypeError, binascii.Error, InvalidOperation, UnicodeDecodeError) as exc:
        raise BadRequestError("This page link is no longer valid. Reload the list.") from exc


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))
