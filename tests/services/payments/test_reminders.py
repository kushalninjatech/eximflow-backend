"""Reminder tone escalation and deterministic drafts."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.copy import all_strings
from app.core.payment_constants import ReminderTone
from app.services.payments.reminders import (
    PriorReminder,
    ReminderFacts,
    compose,
    plan_reminder,
    tone_for_days,
)

TODAY = date(2026, 12, 1)
C, FR, FI, FN = (
    ReminderTone.COURTESY,
    ReminderTone.FRIENDLY,
    ReminderTone.FIRM,
    ReminderTone.FINAL,
)


@pytest.mark.parametrize(
    ("days", "tone"),
    [(-10, None), (-4, None), (-3, C), (0, C), (1, FR), (14, FR), (15, FI), (44, FI), (45, FN)],
)
def test_tone_by_days_overdue(days: int, tone: ReminderTone | None) -> None:
    assert tone_for_days(days) is tone


def prior(tone: ReminderTone, days_ago: int) -> PriorReminder:
    return PriorReminder(tone, TODAY - timedelta(days=days_ago))


def test_first_reminder_follows_days_overdue() -> None:
    assert plan_reminder(20, [], TODAY) is FI


def test_each_reminder_is_firmer_than_the_last() -> None:
    assert plan_reminder(3, [prior(FR, 8)], TODAY) is FI
    assert plan_reminder(3, [prior(FR, 20), prior(FI, 9)], TODAY) is FN


def test_final_stays_final() -> None:
    assert plan_reminder(100, [prior(FN, 30)], TODAY) is FN


def test_days_overdue_can_jump_past_escalation() -> None:
    assert plan_reminder(60, [prior(FR, 30)], TODAY) is FN


def test_not_again_within_the_gap() -> None:
    assert plan_reminder(20, [prior(FR, 3)], TODAY) is None
    assert plan_reminder(20, [prior(FR, 3)], TODAY, min_gap_days=2) is FI


def test_courtesy_note_only_once() -> None:
    assert plan_reminder(-1, [prior(C, 10)], TODAY) is None
    assert plan_reminder(2, [prior(C, 10)], TODAY) is FR


def test_courtesy_note_does_not_delay_the_first_overdue_reminder() -> None:
    assert plan_reminder(1, [prior(C, 4)], TODAY) is FR


def test_compose_fills_every_tone() -> None:
    facts = ReminderFacts(
        company="Meridian Exports (synthetic)",
        customer="Rhein Chemie Synthetic GmbH",
        contact="Anna Synthetic",
        invoice_ref="INV/26-27/0418",
        currency="USD",
        outstanding=Decimal("12450"),
        due_date=date(2026, 11, 1),
        days_overdue=30,
    )
    for tone in ReminderTone:
        draft = compose(tone, facts)
        assert draft.tone is tone
        assert "INV/26-27/0418" in draft.subject
        assert "USD 12,450.00" in draft.body
        assert "Anna Synthetic" in draft.body
        assert "{" not in draft.body
        assert "agent" not in (draft.subject + draft.body).lower()


def test_copy_never_says_agent() -> None:
    assert not [s for s in all_strings() if "agent" in s.lower()]
