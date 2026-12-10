"""Licence timers without a database (ADR 0376 amendment, #306): which timers a licence's status
and dates call for, their keys and days, the registry and copy entries, and `next_due`."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.core import copy
from app.models.relief import ReliefAuthorisation, ReliefStatus
from app.schemas.licence import LicenceDue, LicenceDueKind
from app.services import licence_timers
from app.services.licence_service import _next_due
from app.services.licence_timers import (
    AFTER,
    LICENCE_CLOSING_DUE_TIMER,
    LICENCE_IMPORT_VALIDITY_TIMER,
    LICENCE_OBLIGATION_DUE_TIMER,
    local_midnight,
    timer_key,
    wanted_slots,
)
from app.services.timer_handlers import default_registry


def licence(status: str = "active") -> ReliefAuthorisation:
    return ReliefAuthorisation(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        number="0310012345",
        pack_code="IN",
        programme_code="ADVANCE_AUTHORISATION",
        issued_on=date(2026, 10, 1),
        import_valid_until=date(2027, 9, 30),
        obligation_due_on=date(2027, 3, 11),
        currency="USD",
        status=status,
    )


def days(status: str, closing: date | None = None) -> dict[tuple[str, int], date]:
    return {(s.kind, s.offset): s.day for s in wanted_slots(licence(status), closing)}


def test_an_active_licence_arms_import_obligation_and_expiry_timers() -> None:
    assert days("active") == {
        (LICENCE_IMPORT_VALIDITY_TIMER, 30): date(2027, 8, 31),
        (LICENCE_IMPORT_VALIDITY_TIMER, 7): date(2027, 9, 23),
        (LICENCE_IMPORT_VALIDITY_TIMER, AFTER): date(2027, 10, 1),
        (LICENCE_OBLIGATION_DUE_TIMER, 90): date(2026, 12, 11),
        (LICENCE_OBLIGATION_DUE_TIMER, 30): date(2027, 2, 9),
        (LICENCE_OBLIGATION_DUE_TIMER, 7): date(2027, 3, 4),
        (LICENCE_OBLIGATION_DUE_TIMER, AFTER): date(2027, 3, 12),
    }


def test_a_fulfilled_licence_keeps_only_the_import_reminders() -> None:
    assert set(days("obligation_fulfilled")) == {
        (LICENCE_IMPORT_VALIDITY_TIMER, 30),
        (LICENCE_IMPORT_VALIDITY_TIMER, 7),
    }


@pytest.mark.parametrize("status", ["closure_applied", "closed", "expired"])
def test_closing_and_expired_licences_arm_nothing(status: str) -> None:
    assert days(status, closing=date(2028, 1, 1)) == {}


def test_a_closing_deadline_a_pack_states_arms_the_closing_reminders() -> None:
    assert {
        k: v
        for k, v in days("active", date(2028, 1, 31)).items()
        if k[0] == LICENCE_CLOSING_DUE_TIMER
    } == {
        (LICENCE_CLOSING_DUE_TIMER, 30): date(2028, 1, 1),
        (LICENCE_CLOSING_DUE_TIMER, 7): date(2028, 1, 24),
    }


def test_no_pack_states_a_closing_deadline_yet() -> None:
    assert licence_timers.closing_due_on(licence(), None) is None


def test_keys_are_per_kind_and_offset() -> None:
    lid = uuid.uuid4()
    assert timer_key(lid, LICENCE_OBLIGATION_DUE_TIMER, 90) == f"licence:{lid}:obligation_due:90"
    assert timer_key(lid, LICENCE_IMPORT_VALIDITY_TIMER, AFTER) == (
        f"licence:{lid}:import_validity:after"
    )


def test_timers_fire_at_local_midnight() -> None:
    assert local_midnight(date(2027, 3, 11), ZoneInfo("UTC")) == datetime(2027, 3, 11, tzinfo=UTC)
    assert local_midnight(date(2027, 3, 11), ZoneInfo("America/New_York")) == datetime(
        2027, 3, 11, 5, tzinfo=UTC
    )


def test_the_three_kinds_are_registered_with_labels() -> None:
    registry = default_registry()
    for kind in licence_timers.LICENCE_TIMER_KINDS:
        assert registry.get(kind) is licence_timers.handle_licence_timer
        assert copy.TIMER_KIND_LABELS[kind]
    assert licence_timers.LICENCE_TIMER_KINDS == (
        "licence_import_validity",
        "licence_obligation_due",
        "licence_closing_due",
    )


def test_texts_carry_the_placeholders_the_handler_fills() -> None:
    params = {
        "number": "N1",
        "programme": "AA",
        "date": "1 Jan 2027",
        "days": 7,
        "remaining": "USD 1",
    }
    for group in ("import", "obligation", "closing", "expired"):
        for part in ("task", "detail"):
            assert copy.LICENCE_TIMERS[f"{group}_{part}"].format(**params)
        assert copy.LICENCE_TIMERS[f"{group}_what"]
        assert copy.LICENCE_TIMERS[f"{group}_when"].format(days=7, date="2027-01-01")


def test_next_due_is_the_nearest_open_date() -> None:
    today = date(2026, 12, 1)
    active = licence("active")
    assert _next_due(active, None, today) == LicenceDue(
        kind=LicenceDueKind.OBLIGATION_DUE, on=date(2027, 3, 11)
    )
    # The import validity can come first; once passed it no longer counts.
    active.import_valid_until = date(2027, 1, 15)
    assert _next_due(active, None, today) == LicenceDue(
        kind=LicenceDueKind.IMPORT_VALIDITY, on=date(2027, 1, 15)
    )
    assert _next_due(active, None, date(2027, 2, 1)) == LicenceDue(
        kind=LicenceDueKind.OBLIGATION_DUE, on=date(2027, 3, 11)
    )
    # A closing deadline competes like any date.
    assert _next_due(active, date(2026, 12, 20), today) == LicenceDue(
        kind=LicenceDueKind.CLOSING_DUE, on=date(2026, 12, 20)
    )
    for status in (ReliefStatus.CLOSURE_APPLIED, ReliefStatus.CLOSED, ReliefStatus.EXPIRED):
        assert _next_due(licence(status.value), date(2028, 1, 1), today) is None
    fulfilled = licence("obligation_fulfilled")
    assert _next_due(fulfilled, None, today) == LicenceDue(
        kind=LicenceDueKind.IMPORT_VALIDITY, on=date(2027, 9, 30)
    )
