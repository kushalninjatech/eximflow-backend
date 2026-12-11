"""#635: the available balance of an import LC for a presentation not yet drawn. Pure."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.models.letter_of_credit import LetterOfCredit
from app.repositories.letter_of_credit import DrawnTotals
from app.services.lc_presentation_received_service import (
    _exceeds,
    available_balance,
    lc_available,
)

LC_ID = uuid.UUID("00000000-0000-7000-8000-000000000635")
ME = uuid.UUID("00000000-0000-7000-8000-000000000001")
OTHER = uuid.UUID("00000000-0000-7000-8000-000000000002")
OTHER_LC = uuid.UUID("00000000-0000-7000-8000-000000000003")


def _lc(
    *,
    plus: str = "0",
    minus: str = "0",
    opening_drawn: str = "0",
    partial: str | None = None,
) -> LetterOfCredit:
    return LetterOfCredit(
        id=LC_ID,
        amount=Decimal("48000.0000"),
        currency="USD",
        tolerance_plus_pct=Decimal(plus),
        tolerance_minus_pct=Decimal(minus),
        partial_shipments=partial,
        opening_drawn_amount=Decimal(opening_drawn),
        opening_settled_amount=Decimal(0),
    )


def test_available_balance_is_not_floored() -> None:
    assert available_balance(Decimal("48000"), Decimal("48000"), Decimal("1000")) == Decimal(
        "-1000"
    )
    assert available_balance(Decimal("48000"), Decimal("49000"), Decimal(0)) == Decimal("-1000")
    assert available_balance(Decimal("48000"), Decimal(0), Decimal(0)) == Decimal("48000")


@pytest.mark.parametrize(
    ("lc_kw", "drawn", "pending", "expected"),
    [
        pytest.param({}, "0", {}, "48000", id="nothing-drawn"),
        pytest.param({}, "30000", {}, "18000", id="drawn-reduces"),
        pytest.param({"plus": "10"}, "0", {}, "52800", id="plus-tolerance"),
        pytest.param({"minus": "10"}, "0", {}, "48000", id="minus-tolerance-ignored"),
        pytest.param({"opening_drawn": "48000"}, "0", {}, "0", id="opening-drawn-full"),
        pytest.param({"opening_drawn": "10000"}, "5000", {}, "33000", id="opening-plus-drawn"),
        pytest.param({}, "0", {(LC_ID, OTHER): "30000"}, "18000", id="other-pending-counts"),
        pytest.param({}, "0", {(LC_ID, ME): "30000"}, "48000", id="own-pending-excluded"),
        pytest.param({}, "0", {(OTHER_LC, OTHER): "30000"}, "48000", id="other-lc-pending-ignored"),
        pytest.param({}, "40000", {(LC_ID, OTHER): "20000"}, "-12000", id="over-drawn-negative"),
    ],
)
def test_available_balance_cases(
    lc_kw: dict[str, str],
    drawn: str,
    pending: dict[tuple[uuid.UUID, uuid.UUID], str],
    expected: str,
) -> None:
    got = lc_available(
        _lc(**lc_kw),
        DrawnTotals(drawn=Decimal(drawn)),
        {k: Decimal(v) for k, v in pending.items()},
        ME,
    )
    assert got == Decimal(expected)


@pytest.mark.parametrize(
    ("amount", "available", "expected"),
    [
        pytest.param("18000", "18000", False, id="equal-fits"),
        pytest.param("18000.0001", "18000", True, id="above-exceeds"),
        pytest.param("1", "-5", True, id="negative-balance"),
        pytest.param("1", None, False, id="no-balance"),
    ],
)
def test_exceeds_is_strict(amount: str, available: str | None, expected: bool) -> None:
    assert _exceeds(Decimal(amount), Decimal(available) if available else None) is expected
