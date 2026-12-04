"""Claims rules without a database (ADR 0378): kinds per direction, the transition table, reasons,
dates, notice days, the time bar and its reminders, base-currency amounts, the board's grouping
and per-currency totals, the schemas, copy and registries. Synthetic data."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.core import copy
from app.core.claim_constants import (
    CLAIM_TIME_BAR_TIMER,
    CLAIM_TRANSITIONS,
    CLOSED_CLAIM_STATUSES,
    DEFAULT_NOTICE_DAYS,
    GROUP_ORDER,
    OPEN_CLAIM_STATUSES,
    ClaimDirection,
    ClaimEventKind,
    ClaimGroupBy,
    ClaimKind,
    ClaimStatus,
    RootCause,
    time_bar_timer_key,
)
from app.core.numbering import DEFAULT_SERIES, render
from app.core.permissions import Permission
from app.core.subjects import SubjectType, spec_for
from app.repositories.claim import GroupTotal
from app.schemas.claim import (
    ClaimCreate,
    ClaimEventRead,
    ClaimRead,
    ClaimSurvey,
    ClaimTransition,
    ClaimUpdate,
)
from app.services.claim_service import (
    board_groups,
    claimed_base,
    dates_ok,
    direction_allowed,
    notice_days_of,
    reason_needed,
    reason_ok,
    transition_allowed,
)
from app.services.claim_timers import deadlines_open, notice_due, reminders, time_bar
from app.services.timer_handlers import default_registry

S = ClaimStatus
R, F = ClaimDirection.RECEIVED.value, ClaimDirection.FILED.value


# ---------------------------------------------------------------- AC2: kinds per direction


@pytest.mark.parametrize(
    ("kind", "direction", "allowed"),
    [
        (ClaimKind.QUALITY, R, True),
        (ClaimKind.QUALITY, F, True),
        (ClaimKind.QUANTITY, R, True),
        (ClaimKind.OTHER, R, True),
        (ClaimKind.TRANSIT_DAMAGE, F, True),
        (ClaimKind.TRANSIT_DAMAGE, R, False),
        (ClaimKind.CREDIT_INSURANCE, F, True),
        (ClaimKind.CREDIT_INSURANCE, R, False),
    ],
)
def test_ac2_transit_damage_and_credit_insurance_are_filed_only(
    kind: ClaimKind, direction: str, allowed: bool
) -> None:
    assert direction_allowed(kind.value, direction) is allowed


# ---------------------------------------------------------------- AC3: the transition table

ALLOWED = {
    (S.DRAFT, S.LODGED),
    (S.LODGED, S.SURVEYING),
    (S.LODGED, S.NEGOTIATING),
    (S.SURVEYING, S.NEGOTIATING),
    (S.NEGOTIATING, S.SURVEYING),
    (S.NEGOTIATING, S.AGREED),
    (S.AGREED, S.NEGOTIATING),
    (S.REJECTED, S.NEGOTIATING),
} | {(s, to) for s in OPEN_CLAIM_STATUSES for to in (S.REJECTED, S.WITHDRAWN)}


@pytest.mark.parametrize("status", list(ClaimStatus))
@pytest.mark.parametrize("to", list(ClaimStatus))
def test_ac3_transition_table_for_filed_claims(status: ClaimStatus, to: ClaimStatus) -> None:
    assert transition_allowed(status.value, to.value, F) is ((status, to) in ALLOWED)


def test_ac3_settled_is_never_a_transition_target_and_closed_claims_mostly_stay_closed() -> None:
    assert all(S.SETTLED not in targets for targets in CLAIM_TRANSITIONS.values())
    assert all(S.DRAFT not in targets for targets in CLAIM_TRANSITIONS.values())
    assert CLAIM_TRANSITIONS[S.SETTLED] == frozenset()
    assert CLAIM_TRANSITIONS[S.WITHDRAWN] == frozenset()


def test_ac3_only_a_claim_we_filed_is_reopened_after_rejection() -> None:
    assert transition_allowed(S.REJECTED, S.NEGOTIATING, F)
    assert not transition_allowed(S.REJECTED, S.NEGOTIATING, R)
    # Otherwise received claims follow the same table.
    assert transition_allowed(S.DRAFT, S.LODGED, R)
    assert transition_allowed(S.AGREED, S.WITHDRAWN, R)


@pytest.mark.parametrize(
    ("status", "to", "needed"),
    [
        (S.LODGED, S.REJECTED, True),
        (S.DRAFT, S.WITHDRAWN, True),
        (S.REJECTED, S.NEGOTIATING, True),
        (S.DRAFT, S.LODGED, False),
        (S.NEGOTIATING, S.AGREED, False),
    ],
)
def test_ac3_reason_needed(status: ClaimStatus, to: ClaimStatus, needed: bool) -> None:
    assert reason_needed(status.value, to.value) is needed


@pytest.mark.parametrize(
    ("reason", "ok"),
    [
        (None, False),
        ("", False),
        ("   too short ", False),
        ("  not enough ", True),
        ("short", False),
        ("x" * 10, True),
    ],
)
def test_ac3_a_reason_has_at_least_ten_characters(reason: str | None, ok: bool) -> None:
    assert reason_ok(reason) is ok


def test_ac3_transition_schema_accepts_settled_to_answer_use_settlement() -> None:
    assert ClaimTransition.model_validate({"to": "settled"}).to is S.SETTLED
    with pytest.raises(ValidationError):
        ClaimTransition.model_validate({"to": "paid"})
    with pytest.raises(ValidationError):
        ClaimTransition.model_validate({"to": "lodged", "reason": "x" * 501})


# ---------------------------------------------------------------- dates and notice


@pytest.mark.parametrize(
    ("incident", "discovered", "notified", "ok"),
    [
        (date(2026, 11, 20), date(2026, 11, 25), date(2026, 11, 26), True),
        (None, None, None, True),
        (date(2026, 11, 25), date(2026, 11, 20), None, False),
        (None, date(2026, 12, 2), None, False),
        (None, None, date(2026, 12, 2), False),
        (date(2026, 12, 1), date(2026, 12, 1), date(2026, 12, 1), True),
    ],
)
def test_dates_are_never_in_the_future_and_discovery_follows_the_incident(
    incident: date | None, discovered: date | None, notified: date | None, ok: bool
) -> None:
    assert dates_ok(incident, discovered, notified, date(2026, 12, 1)) is ok


@pytest.mark.parametrize(
    ("marine", "days"),
    [
        (None, DEFAULT_NOTICE_DAYS),
        ({}, DEFAULT_NOTICE_DAYS),
        ({"notice_days": 14}, 14),
        ({"notice_days": 0}, 0),
        ({"notice_days": "14"}, DEFAULT_NOTICE_DAYS),
        ({"notice_days": True}, DEFAULT_NOTICE_DAYS),
        ({"notice_days": -3}, DEFAULT_NOTICE_DAYS),
    ],
)
def test_notice_days_come_from_the_marine_policy_else_thirty(
    marine: dict[str, Any] | None, days: int
) -> None:
    assert DEFAULT_NOTICE_DAYS == 30
    assert notice_days_of(marine) == days


def test_ac1_notice_due_is_discovery_plus_notice_days() -> None:
    assert notice_due(date(2026, 11, 25), 30) == date(2026, 12, 25)
    assert notice_due(None, 30) is None


# ---------------------------------------------------------------- AC6: time bar and reminders


def _bar(status: ClaimStatus = S.DRAFT, direction: str = R, **kw: Any) -> date | None:
    args: dict[str, Any] = {
        "kind": ClaimKind.QUALITY.value,
        "notice_due_on": None,
        "suit_due_on": None,
        "due_date": None,
        **kw,
    }
    return time_bar(status=status.value, direction=direction, **args)


def test_ac6_time_bar_is_the_nearest_open_deadline() -> None:
    assert _bar() is None
    assert _bar(notice_due_on=date(2026, 12, 25)) == date(2026, 12, 25)
    assert _bar(notice_due_on=date(2026, 12, 25), suit_due_on=date(2026, 12, 20)) == date(
        2026, 12, 20
    )
    # The invoice's due date counts only for credit insurance.
    assert _bar(notice_due_on=date(2026, 12, 25), due_date=date(2026, 12, 10)) == date(2026, 12, 25)
    assert _bar(
        direction=F,
        kind=ClaimKind.CREDIT_INSURANCE.value,
        notice_due_on=date(2026, 12, 25),
        due_date=date(2026, 12, 10),
    ) == date(2026, 12, 10)


@pytest.mark.parametrize(
    ("status", "direction", "open_"),
    [
        (S.DRAFT, R, True),
        (S.AGREED, F, True),
        (S.SETTLED, F, False),
        (S.WITHDRAWN, R, False),
        (S.REJECTED, R, False),
        # A claim we filed can be disputed after a rejection, until the time bar.
        (S.REJECTED, F, True),
    ],
)
def test_ac6_deadlines_close_with_the_claim(
    status: ClaimStatus, direction: str, open_: bool
) -> None:
    assert deadlines_open(status.value, direction) is open_
    bar = _bar(status, direction, notice_due_on=date(2026, 12, 25))
    assert (bar is not None) is open_


def test_ac6_reminders_seven_and_one_day_before_at_the_start_of_the_day() -> None:
    cid = uuid.uuid4()
    bar = date(2026, 12, 25)
    got = reminders(cid, bar, date(2026, 12, 1))
    assert [(r.days, r.due_at, r.key) for r in got] == [
        (7, datetime(2026, 12, 18, tzinfo=UTC), f"claim:{cid}:time_bar_7d:2026-12-25"),
        (1, datetime(2026, 12, 24, tzinfo=UTC), f"claim:{cid}:time_bar_1d:2026-12-25"),
    ]
    assert time_bar_timer_key(cid, 7, bar) == got[0].key


def test_ac6_a_reminder_whose_day_passed_is_not_armed() -> None:
    cid = uuid.uuid4()
    bar = date(2026, 12, 5)
    assert [r.days for r in reminders(cid, bar, date(2026, 12, 1))] == [1]
    assert [r.days for r in reminders(cid, bar, date(2026, 11, 28))] == [7, 1]
    assert reminders(cid, bar, date(2026, 12, 5)) == []
    assert reminders(cid, None, date(2026, 12, 1)) == []


def test_ac6_the_time_bar_timer_is_registered_and_labelled() -> None:
    assert CLAIM_TIME_BAR_TIMER in default_registry().kinds()
    assert copy.TIMER_KIND_LABELS[CLAIM_TIME_BAR_TIMER]


# ---------------------------------------------------------------- AC1: base currency


def test_ac1_claimed_base_at_the_rate_rounded_once() -> None:
    assert claimed_base(Decimal("4800.00"), "USD", Decimal("84.123456"), "INR") == Decimal(
        "403792.59"
    )
    assert claimed_base(Decimal("4800"), "USD", None, "INR") is None
    # A claim in the base currency is its own base amount.
    assert claimed_base(Decimal("1234.5"), "INR", None, "INR") == Decimal("1234.50")
    assert claimed_base(Decimal("100"), "USD", Decimal("150.5"), "JPY") == Decimal("15050")


# ---------------------------------------------------------------- AC4: the board


def _row(
    key: str, currency: str, count: int, total: str | None, visible: int | None = None
) -> GroupTotal:
    return GroupTotal(
        key,
        currency,
        count,
        count if visible is None else visible,
        None if total is None else Decimal(total),
    )


def test_ac4_board_groups_in_workflow_order_with_totals_per_currency() -> None:
    totals = [
        _row("negotiating", "USD", 1, "4800"),
        _row("draft", "EUR", 2, "1500.50"),
        _row("draft", "USD", 1, "200"),
        _row("lodged", "USD", 3, "900"),
    ]
    board = board_groups(ClaimGroupBy.STATUS, totals, [], copy.CLAIM_STATUS_LABELS)
    assert [g.key for g in board.groups] == ["draft", "lodged", "negotiating"]
    assert board.total == 7
    draft = board.groups[0]
    assert (draft.label, draft.count) == ("Draft", 3)
    # EUR and USD are never added together.
    assert [(t.currency, t.amount) for t in draft.totals] == [
        ("EUR", Decimal("1500.50")),
        ("USD", Decimal("200")),
    ]


def test_ac7_board_totals_leave_out_hidden_amounts_but_keep_the_counts() -> None:
    totals = [_row("received", "USD", 2, None, visible=0), _row("filed", "USD", 1, "50")]
    board = board_groups(ClaimGroupBy.DIRECTION, totals, [], copy.CLAIM_DIRECTION_LABELS)
    assert next((g.key, g.count, g.totals) for g in board.groups) == ("received", 2, [])
    assert board.groups[1].totals[0].amount == Decimal("50")


def test_group_order_and_labels_cover_every_value() -> None:
    assert GROUP_ORDER[ClaimGroupBy.STATUS] == tuple(ClaimStatus)
    assert set(copy.CLAIM_STATUS_LABELS) == {s.value for s in ClaimStatus}
    assert set(copy.CLAIM_KIND_LABELS) == {k.value for k in ClaimKind}
    assert set(copy.CLAIM_DIRECTION_LABELS) == {d.value for d in ClaimDirection}
    assert not OPEN_CLAIM_STATUSES & CLOSED_CLAIM_STATUSES
    assert len(RootCause) == 11
    assert {k.value for k in ClaimEventKind} >= {"created", "status", "edit", "survey"}


def test_copy_never_says_agent() -> None:
    texts = [
        *copy.CLAIMS.values(),
        *copy.CLAIM_STATUS_LABELS.values(),
        *copy.CLAIM_KIND_LABELS.values(),
        *copy.CLAIM_EVENTS.values(),
        *copy.CLAIM_FIELD_LABELS.values(),
    ]
    assert not [t for t in texts if "agent" in t.lower()]


# ---------------------------------------------------------------- registries


def test_claims_are_numbered_by_fiscal_year() -> None:
    template, _ = DEFAULT_SERIES["claim"]
    assert render(template, 1, date(2026, 12, 3), 4) == "CLM/26-27/0001"
    assert render(template, 12, date(2026, 12, 3), 1) == "CLM/2026/0012"


def test_claims_are_trade_records() -> None:
    spec = spec_for(SubjectType.CLAIM)
    assert (spec.read, spec.write) == (Permission.TRADE_READ, Permission.TRADE_WRITE)
    assert copy.SUBJECT_LABELS["claim"] == "Claim"


# ---------------------------------------------------------------- schemas


def _create(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "quality",
        "direction": "received",
        "title": "Moisture above spec, lot B-2611-01",
        "counterparty": {"name": "Nordhafen Handel GmbH", "role": "buyer"},
        "claimed": {"amount": "4800.00", "currency": "usd"},
        **kw,
    }


def test_create_schema_takes_the_frontend_body() -> None:
    body = ClaimCreate.model_validate(
        _create(invoice_ref="INV-26-0042", buyer_name="ignored", discovered_on="2026-11-25")
    )
    assert body.claimed.currency == "USD"
    assert body.invoice_ref == "INV-26-0042"
    assert "buyer_name" not in body.model_dump()


@pytest.mark.parametrize(
    "bad",
    [
        {"claimed": {"amount": 4800.0, "currency": "USD"}},
        {"claimed": {"amount": "48.12345", "currency": "USD"}},
        {"title": "   "},
        {"kind": "breakage"},
        {"counterparty": {"name": "X", "role": "bank"}},
        {"surprise": True},
    ],
)
def test_create_schema_refuses_bad_input(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClaimCreate.model_validate(_create(**bad))


@pytest.mark.parametrize("field", ["title", "counterparty", "claimed"])
def test_update_cannot_clear_what_a_claim_always_has(field: str) -> None:
    with pytest.raises(ValidationError):
        ClaimUpdate.model_validate({field: None})
    assert ClaimUpdate.model_validate({"assessed": None}).model_fields_set == {"assessed"}


def test_update_refuses_kind_and_direction() -> None:
    with pytest.raises(ValidationError):
        ClaimUpdate.model_validate({"kind": "quantity"})
    with pytest.raises(ValidationError):
        ClaimUpdate.model_validate({"direction": "filed"})


def test_survey_schema_round_trips_through_json() -> None:
    survey = ClaimSurvey.model_validate(
        {
            "surveyor": "Synthetic Surveyors Ltd",
            "inspected_on": "2026-11-28",
            "assessed_loss": {"amount": "3900", "currency": "USD"},
        }
    )
    stored = survey.model_dump(mode="json")
    assert ClaimSurvey.model_validate(stored) == survey


def test_event_read_says_from_and_to() -> None:
    event = ClaimEventRead(
        at=datetime(2026, 12, 1, tzinfo=UTC),
        by_name="Owner",
        kind=ClaimEventKind.STATUS,
        from_=S.DRAFT,
        to=S.LODGED,
        text=None,
    )
    dumped = event.model_dump(mode="json", by_alias=True)
    assert (dumped["from"], dumped["to"]) == ("draft", "lodged")


def test_read_carries_every_frontend_claim_field() -> None:
    frontend = {
        "id", "ref", "kind", "direction", "status", "title", "counterparty", "buyer_name",
        "shipment_id", "shipment_ref", "sales_order_ref", "invoice_ref", "policy_id",
        "policy_no", "claimed", "assessed", "agreed", "settled", "recovered", "net",
        "claimed_base", "fx_rate", "incident_date", "discovered_on", "notified_on", "time_bar",
        "owner_id", "owner_name", "evidence_count", "settlement_pending", "version",
        "archived_at", "created_at", "updated_at",
    }  # fmt: skip
    assert frontend <= set(ClaimRead.model_fields)
    assert {"notice_due_on", "suit_due_on", "amounts_visible"} <= set(ClaimRead.model_fields)
