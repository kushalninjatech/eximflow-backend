"""Keyset cursors carry plain dates too (lists sorted by a due date), distinct from datetimes."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from app.core.pagination import decode_cursor, encode_cursor


def test_dates_round_trip_as_dates() -> None:
    key = uuid.uuid4()
    values = (date(2026, 12, 1), key)
    decoded = decode_cursor(encode_cursor(values), arity=2)
    assert decoded == values
    assert type(decoded[0]) is date


def test_datetimes_stay_datetimes() -> None:
    moment = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    (decoded,) = decode_cursor(encode_cursor((moment,)), arity=1)
    assert decoded == moment
    assert isinstance(decoded, datetime)
