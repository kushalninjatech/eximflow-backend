"""LC lifecycle, scrutiny clauses and utilisation (ADR 0099): the pure rules."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.rules_constants import LCStatus, ShipmentTerm
from app.rules.lc.lifecycle import (
    LCDrawingCounts,
    LCTransitionError,
    allowed_targets,
    check_transition,
)
from app.rules.lc.scrutiny import (
    Clause,
    ClauseSource,
    Decision,
    ScrutinyTerms,
    clauses,
    is_stale,
)
from app.rules.lc.utilisation import days_until, utilisation

TODAY = date(2026, 12, 1)
EXPIRY = date(2027, 2, 28)
NONE = LCDrawingCounts()
S = LCStatus


def _check(
    current: LCStatus,
    to: LCStatus,
    *,
    reason: str | None = "Synthetic reason",
    today: date = TODAY,
    drawings: LCDrawingCounts = NONE,
) -> None:
    check_transition(current, to, reason=reason, expiry_date=EXPIRY, today=today, drawings=drawings)


@pytest.mark.parametrize(
    ("current", "to"),
    [
        (S.RECEIVED, S.UNDER_REVIEW),
        (S.UNDER_REVIEW, S.AMENDMENT_REQUESTED),
        (S.AMENDMENT_REQUESTED, S.ACCEPTED),
        (S.ACCEPTED, S.UTILIZED),
        (S.DRAFT_RECEIVED, S.RECEIVED),
        (S.ACCEPTED, S.CLOSED),
        (S.RECEIVED, S.CANCELLED),
        (S.EXPIRED, S.CLOSED),
    ],
)
def test_allowed_moves(current: LCStatus, to: LCStatus) -> None:
    _check(current, to)


@pytest.mark.parametrize(
    ("current", "to", "kwargs", "code"),
    [
        (S.RECEIVED, S.RECEIVED, {}, "illegal_transition"),
        (S.CLOSED, S.ACCEPTED, {}, "illegal_transition"),
        (S.CANCELLED, S.CLOSED, {}, "illegal_transition"),
        (S.EXPIRED, S.ACCEPTED, {}, "illegal_transition"),
        (S.ACCEPTED, S.DRAFT_RECEIVED, {}, "illegal_transition"),
        (S.ACCEPTED, S.CANCELLED, {"reason": "  "}, "reason_required"),
        (S.ACCEPTED, S.CANCELLED, {"drawings": LCDrawingCounts(live=1)}, "has_drawings"),
        (S.ACCEPTED, S.CLOSED, {"drawings": LCDrawingCounts(live=1, open=1)}, "open_drawings"),
        (S.ACCEPTED, S.EXPIRED, {}, "not_expired"),
        (S.ACCEPTED, S.EXPIRED, {"today": EXPIRY}, "not_expired"),
    ],
)
def test_refused_moves(
    current: LCStatus, to: LCStatus, kwargs: dict[str, object], code: str
) -> None:
    with pytest.raises(LCTransitionError) as exc:
        _check(current, to, **kwargs)  # type: ignore[arg-type]
    assert exc.value.code == code


def test_expiry_after_the_date_and_closing_with_settled_drawings() -> None:
    _check(S.ACCEPTED, S.EXPIRED, today=date(2027, 3, 1))
    # Settled drawings are live (cancel refused) but not open (close allowed).
    _check(S.ACCEPTED, S.CLOSED, drawings=LCDrawingCounts(live=2, open=0))


def test_allowed_targets_lists_what_the_page_can_offer() -> None:
    targets = allowed_targets(S.RECEIVED, expiry_date=EXPIRY, today=TODAY, drawings=NONE)
    assert S.EXPIRED not in targets
    assert S.RECEIVED not in targets
    assert {S.UNDER_REVIEW, S.ACCEPTED, S.CLOSED, S.CANCELLED} <= set(targets)
    ended = allowed_targets(S.EXPIRED, expiry_date=EXPIRY, today=TODAY, drawings=NONE)
    assert ended == [S.CLOSED]
    assert allowed_targets(S.CLOSED, expiry_date=EXPIRY, today=TODAY, drawings=NONE) == []


def _terms(**kw: object) -> ScrutinyTerms:
    base: dict[str, object] = {
        "lc_number": "SYN-LC-1",
        "currency": "USD",
        "amount": Decimal("100000"),
        "expiry_date": EXPIRY,
    }
    return ScrutinyTerms(**{**base, **kw})  # type: ignore[arg-type]


def _by_key(items: list[Clause]) -> dict[str, Clause]:
    return {c.key: c for c in items}


def test_only_the_tags_the_lc_carries_become_clauses() -> None:
    keys = [c.key for c in clauses(_terms(), today=TODAY)]
    assert keys == ["32B", "31D", "48"]
    rich = _terms(
        tolerance_plus_pct=Decimal(5),
        tolerance_minus_pct=Decimal(5),
        partial_shipments=ShipmentTerm.NOT_ALLOWED,
        transhipment=ShipmentTerm.ALLOWED,
        port_of_loading="NHAVA SHEVA",
        latest_shipment_date=date(2027, 1, 31),
        goods_description="SYNTHETIC RESIN",
        documents=(ClauseSource(1, "COMMERCIAL INVOICE IN 3 COPIES"),),
        conditions=(ClauseSource(1, "INSPECTION CERTIFICATE BY APPLICANT", is_risky=True),),
    )
    items = _by_key(clauses(rich, today=TODAY))
    assert items["39A"].text == "+5% / -5%"
    assert items["43P"].text == "not_allowed"
    assert items["46A.1"].label == "Document 1"
    assert items["47A.1"].flags == ("soft_clause",)
    assert items["32B"].text == "USD 100000"


@pytest.mark.parametrize(
    ("terms", "key", "flag"),
    [
        ({"presentation_days": 15}, "48", "presentation_period_short"),
        ({"latest_shipment_date": date(2027, 2, 20)}, "44C", "presentation_window_short"),
        ({"latest_shipment_date": date(2026, 11, 1)}, "44C", "latest_shipment_passed"),
        ({"expiry_date": date(2026, 11, 30)}, "31D", "expiry_passed"),
        ({"transhipment": ShipmentTerm.NOT_ALLOWED}, "43T", "transhipment_prohibited"),
    ],
)
def test_deterministic_flags(terms: dict[str, object], key: str, flag: str) -> None:
    items = _by_key(clauses(_terms(**terms), today=TODAY))
    assert flag in items[key].flags


def test_a_changed_clause_makes_its_decision_stale() -> None:
    clause = _by_key(clauses(_terms(), today=TODAY))["32B"]
    assert not is_stale(clause, Decision("ok", "USD 100000"))
    assert is_stale(clause, Decision("ok", "USD 90000"))
    assert not is_stale(clause, None)


def test_utilisation_with_tolerance() -> None:
    u = utilisation(
        amount=Decimal("100000"),
        currency="USD",
        tolerance_plus_pct=Decimal(10),
        tolerance_minus_pct=Decimal(5),
        partial_shipments=ShipmentTerm.ALLOWED,
        drawn=Decimal("45000.50"),
        settled=Decimal("0"),
    )
    assert u.maximum == Decimal("110000.00")
    assert u.minimum_full == Decimal("95000.00")
    assert u.balance == Decimal("64999.50")
    assert u.utilised_pct == Decimal("45.00")


def test_utilisation_art_30c_without_tolerance_and_no_partials() -> None:
    u = utilisation(
        amount=Decimal("100000"),
        currency="USD",
        tolerance_plus_pct=Decimal(0),
        tolerance_minus_pct=Decimal(0),
        partial_shipments=ShipmentTerm.NOT_ALLOWED,
        drawn=Decimal("0"),
        settled=Decimal("0"),
    )
    assert u.maximum == Decimal("100000.00")
    assert u.minimum_full == Decimal("95000.00")


def test_overdrawn_balance_is_never_negative_and_jpy_has_no_decimals() -> None:
    u = utilisation(
        amount=Decimal("1000000"),
        currency="JPY",
        tolerance_plus_pct=Decimal("2.5"),
        tolerance_minus_pct=Decimal(0),
        partial_shipments=None,
        drawn=Decimal("2000000"),
        settled=Decimal("0"),
    )
    assert u.maximum == Decimal("1025000")
    assert u.balance == Decimal(0)
    assert days_until(None, TODAY) is None
    assert days_until(date(2026, 12, 11), TODAY) == 10
