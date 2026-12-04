"""Bank guarantees, the pure rules: the current amount after reductions, days to expiry, the
dates each deadline falls on (and the day a guarantee lapses), when a timer fires, the state
machine table and the schemas' input rules. Hermetic: no database. Synthetic data."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core.money_constants import (
    GUARANTEE_TRANSITIONS,
    LIVE_GUARANTEE_STATUSES,
    GuaranteeDeadline,
    GuaranteeStatus,
    GuaranteeTransition,
)
from app.schemas.bank_guarantee import (
    BankGuaranteeCreate,
    BankGuaranteeUpdate,
    GuaranteeEventCreate,
    GuaranteeTransitionBody,
)
from app.services.bank_guarantee_service import (
    claim_end,
    current_amount,
    days_to_expiry,
    deadline_dates,
    final_day,
    timer_due_at,
)

D = Decimal


# ---------------------------------------------------------------- amounts


def test_without_reductions_the_current_amount_is_the_amount() -> None:
    assert current_amount(D("30000"), []) == D("30000")


def test_the_current_amount_is_the_lowest_reduction() -> None:
    assert current_amount(D("30000"), [D("20000"), D("12000.50")]) == D("12000.50")


def test_a_reduction_list_in_any_order_gives_the_same_answer() -> None:
    assert current_amount(D("30000"), [D("12000"), D("20000")]) == D("12000")


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("expiry", "today", "days"),
    [
        (date(2027, 3, 31), date(2026, 12, 5), 116),  # the ticket's example
        (date(2026, 12, 5), date(2026, 12, 5), 0),
        (date(2026, 12, 1), date(2026, 12, 5), -4),
    ],
)
def test_days_to_expiry(expiry: date, today: date, days: int) -> None:
    assert days_to_expiry(expiry, today) == days


def test_the_claim_period_may_end_after_the_expiry() -> None:
    assert claim_end(date(2027, 3, 31), date(2027, 4, 15)) == date(2027, 4, 15)
    assert final_day(date(2027, 3, 31), date(2027, 4, 15)) == date(2027, 4, 15)


def test_without_a_claim_period_it_ends_on_the_expiry_date() -> None:
    assert claim_end(date(2027, 3, 31), None) == date(2027, 3, 31)
    assert final_day(date(2027, 3, 31), None) == date(2027, 3, 31)


def test_a_claim_period_before_the_expiry_does_not_shorten_the_guarantee() -> None:
    assert final_day(date(2027, 3, 31), date(2027, 3, 1)) == date(2027, 3, 31)


def test_deadlines_follow_the_ticket_example() -> None:
    dates = deadline_dates(date(2027, 3, 31), date(2027, 4, 15))
    assert dates[GuaranteeDeadline.EXPIRY_30] == date(2027, 3, 1)
    assert dates[GuaranteeDeadline.EXPIRY_7] == date(2027, 3, 24)
    assert dates[GuaranteeDeadline.CLAIM_END] == date(2027, 4, 15)
    # Only the day after the claim period ends does a live guarantee expire.
    assert dates[GuaranteeDeadline.LAPSE] == date(2027, 4, 16)


def test_without_a_claim_period_the_alert_and_the_lapse_follow_the_expiry() -> None:
    dates = deadline_dates(date(2027, 3, 31), None)
    assert dates[GuaranteeDeadline.CLAIM_END] == date(2027, 3, 31)
    assert dates[GuaranteeDeadline.LAPSE] == date(2027, 4, 1)


def test_the_lapse_crosses_a_year_end() -> None:
    assert deadline_dates(date(2026, 12, 31), None)[GuaranteeDeadline.LAPSE] == date(2027, 1, 1)


def test_a_deadline_fires_at_local_midnight_on_its_day() -> None:
    assert timer_due_at(date(2027, 3, 1), ZoneInfo("UTC")) == datetime(2027, 3, 1, tzinfo=UTC)
    kolkata = timer_due_at(date(2027, 3, 1), ZoneInfo("Asia/Kolkata"))
    assert kolkata == datetime(2027, 2, 28, 18, 30, tzinfo=UTC)


# ---------------------------------------------------------------- state machine


def test_the_table_covers_every_status() -> None:
    assert set(GUARANTEE_TRANSITIONS) == set(GuaranteeStatus)


@pytest.mark.parametrize(
    "status", [GuaranteeStatus.RELEASED, GuaranteeStatus.EXPIRED, GuaranteeStatus.CANCELLED]
)
def test_closed_statuses_go_nowhere(status: GuaranteeStatus) -> None:
    assert GUARANTEE_TRANSITIONS[status] == frozenset()


def test_a_draft_can_only_be_activated_or_cancelled() -> None:
    assert GUARANTEE_TRANSITIONS[GuaranteeStatus.DRAFT] == {
        GuaranteeTransition.ACTIVE,
        GuaranteeTransition.CANCELLED,
    }


def test_nothing_goes_back_to_active() -> None:
    for status, targets in GUARANTEE_TRANSITIONS.items():
        if status != GuaranteeStatus.DRAFT:
            assert GuaranteeTransition.ACTIVE not in targets, status


def test_a_claimed_guarantee_can_only_be_released() -> None:
    assert GUARANTEE_TRANSITIONS[GuaranteeStatus.CLAIMED] == {GuaranteeTransition.RELEASED}


def test_live_statuses_are_active_and_reduced() -> None:
    assert {GuaranteeStatus.ACTIVE, GuaranteeStatus.REDUCED} == LIVE_GUARANTEE_STATUSES


# ---------------------------------------------------------------- schemas

PARTY = "0190c1a0-0000-7000-8000-000000000001"


def create(**kw: object) -> dict[str, object]:
    return {
        "direction": "issued",
        "instrument": "guarantee",
        "purpose": "advance_payment",
        "amount": "30000",
        "currency": "usd",
        "issue_date": "2026-12-05",
        "expiry_date": "2027-03-31",
        "applicant_id": PARTY,
        "beneficiary_id": PARTY,
        "issuing_bank_id": PARTY,
        **kw,
    }


def test_the_ticket_example_parses() -> None:
    g = BankGuaranteeCreate.model_validate(create(rules="urdg_758", claim_period_end="2027-04-15"))
    assert g.currency == "USD"
    assert g.amount == D("30000")
    assert g.rules.value == "urdg_758"


def test_rules_default_to_none() -> None:
    assert BankGuaranteeCreate.model_validate(create()).rules.value == "none"


@pytest.mark.parametrize(
    "bad",
    [
        {"amount": "0"},
        {"amount": "-1"},
        {"amount": "1.00001"},
        {"direction": "sideways"},
        {"instrument": "bond"},
        {"purpose": "fun"},
        {"rules": "icc"},
        {"currency": "US"},
        {"our_ref": ""},
        {"unknown_field": 1},
    ],
)
def test_malformed_creates_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BankGuaranteeCreate.model_validate(create(**bad))


def test_a_patch_cannot_clear_a_required_field_but_can_clear_an_optional_one() -> None:
    with pytest.raises(ValidationError):
        BankGuaranteeUpdate.model_validate({"expiry_date": None})
    cleared = BankGuaranteeUpdate.model_validate({"claim_period_end": None, "notes": None})
    assert cleared.model_fields_set == {"claim_period_end", "notes"}


def test_event_and_transition_bodies() -> None:
    e = GuaranteeEventCreate.model_validate(
        {"kind": "claim", "on_date": "2027-02-01", "amount": "5000", "result": "pending"}
    )
    assert e.result is not None
    assert e.result.value == "pending"
    with pytest.raises(ValidationError):
        GuaranteeEventCreate.model_validate(
            {"kind": "claim", "on_date": "2027-02-01", "result": "won"}
        )
    with pytest.raises(ValidationError):
        GuaranteeTransitionBody.model_validate({"to": "expired"})
    with pytest.raises(ValidationError):
        GuaranteeTransitionBody.model_validate({"to": "reduced"})
    assert (
        GuaranteeTransitionBody.model_validate({"to": "cancelled", "reason": " why "}).reason
        == "why"
    )


def test_paid_claims_draw_down_the_outstanding_amount() -> None:
    from types import SimpleNamespace

    from app.services.bank_guarantee_service import outstanding_amount, pending_claims

    def ev(kind: str, amount: str, result: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(kind=kind, amount=D(amount), result=result)

    events = [
        ev("reduction", "12000.50"),
        ev("claim", "5000", "pending"),
        ev("claim", "5000", "paid"),
    ]
    assert outstanding_amount(D("30000"), events) == D("7000.50")  # type: ignore[arg-type]
    assert pending_claims(events) == 0  # type: ignore[arg-type]
    assert pending_claims(events[:2]) == 1  # type: ignore[arg-type]
    assert (
        outstanding_amount(D("100"), [ev("claim", "100", "paid"), ev("claim", "1", "refused")]) == 0
    )  # type: ignore[arg-type]


def test_a_claimed_guarantee_times_out_only_while_something_is_outstanding() -> None:
    from app.services.bank_guarantee_service import times_out

    assert times_out(GuaranteeStatus.ACTIVE, D("0"))
    assert times_out(GuaranteeStatus.CLAIMED, D("0.01"))
    assert not times_out(GuaranteeStatus.CLAIMED, D("0"))
    assert not times_out(GuaranteeStatus.RELEASED, D("100"))
