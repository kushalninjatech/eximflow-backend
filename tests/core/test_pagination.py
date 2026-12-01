from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.exceptions import BadRequestError
from app.core.pagination import MAX_LIMIT, clamp_limit, decode_cursor, encode_cursor


@pytest.mark.parametrize(
    "values",
    [
        (datetime(2026, 12, 1, 9, 30, tzinfo=UTC), uuid.UUID(int=7)),
        ("Rhein Chemie", uuid.UUID(int=1)),
        (Decimal("1234.5000"), 42, True, None),
        (0, False),
    ],
)
def test_round_trip_keeps_types(values: tuple[object, ...]) -> None:
    decoded = decode_cursor(encode_cursor(values), arity=len(values))  # type: ignore[arg-type]
    assert decoded == values
    assert [type(v) for v in decoded] == [type(v) for v in values]


def test_cursor_is_url_safe_and_unpadded() -> None:
    c = encode_cursor(("a" * 40, uuid.uuid4()))
    for ch in "=+/":
        assert ch not in c


@pytest.mark.parametrize("bad", ["", "not-base64!!", "W10", encode_cursor(("x",)), "e30"])
def test_bad_or_wrong_arity_cursor_is_400(bad: str) -> None:
    with pytest.raises(BadRequestError):
        decode_cursor(bad, arity=2)


def test_tampered_type_tag_rejected() -> None:
    import base64

    forged = base64.urlsafe_b64encode(b'[["z",1],["u","x"]]').decode().rstrip("=")
    with pytest.raises(BadRequestError):
        decode_cursor(forged, arity=2)


def test_naive_datetime_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        encode_cursor((datetime(2026, 1, 1),))  # noqa: DTZ001


@pytest.mark.parametrize(
    ("given", "expected"), [(None, 50), (0, 1), (-5, 1), (10, 10), (10_000, MAX_LIMIT)]
)
def test_clamp_limit(given: int | None, expected: int) -> None:
    assert clamp_limit(given) == expected
