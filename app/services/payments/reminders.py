"""Payment reminders: which tone, when, and the deterministic draft (ADR 0044).

Tone escalates with days overdue and with the reminders already drafted for the invoice:
courtesy (due within 3 days) → friendly (1-14 days late) → firm (15-44) → final (45+). A reminder
after an earlier one is at least one step firmer, never sooner than `min_gap_days` after the last
overdue reminder, and the courtesy note goes out once. Drafts never carry bank details (the outbound scanner would block
them for a customer anyway) and every draft goes through Approvals.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.core import copy
from app.core.payment_constants import TONE_ORDER, ReminderTone
from app.services.payments.money import fmt

COURTESY_DAYS = 3
MIN_GAP_DAYS = 7
# Timers per invoice, in days from the due date: the courtesy note and each escalation step.
TIMER_OFFSETS: tuple[int, ...] = (-COURTESY_DAYS, 1, 15, 45)


@dataclass(frozen=True)
class PriorReminder:
    tone: ReminderTone
    drafted_on: date


def tone_for_days(days_overdue: int) -> ReminderTone | None:
    if days_overdue < -COURTESY_DAYS:
        return None
    if days_overdue <= 0:
        return ReminderTone.COURTESY
    if days_overdue <= 14:
        return ReminderTone.FRIENDLY
    if days_overdue <= 44:
        return ReminderTone.FIRM
    return ReminderTone.FINAL


def _step(tone: ReminderTone) -> int:
    return TONE_ORDER.index(tone)


def plan_reminder(
    days_overdue: int,
    prior: Sequence[PriorReminder],
    today: date,
    *,
    min_gap_days: int = MIN_GAP_DAYS,
) -> ReminderTone | None:
    """The tone of the next reminder, or None when none is due yet."""
    by_days = tone_for_days(days_overdue)
    if by_days is None:
        return None
    if not prior:
        return by_days
    if by_days is ReminderTone.COURTESY:
        return None  # the courtesy note goes out once, before anything firmer
    # The gap is between overdue reminders: a courtesy note before the due date doesn't delay
    # the first reminder after it.
    overdue = [p for p in prior if p.tone is not ReminderTone.COURTESY]
    if overdue:
        last = max(overdue, key=lambda p: p.drafted_on)
        if (today - last.drafted_on).days < min_gap_days:
            return None
    firmest = max(_step(p.tone) for p in prior)
    escalated = TONE_ORDER[min(firmest + 1, len(TONE_ORDER) - 1)]
    return TONE_ORDER[max(_step(by_days), _step(escalated))]


@dataclass(frozen=True)
class ReminderFacts:
    company: str
    customer: str
    contact: str | None
    invoice_ref: str
    currency: str
    outstanding: Decimal
    due_date: date
    days_overdue: int


@dataclass(frozen=True)
class ReminderDraft:
    tone: ReminderTone
    subject: str
    body: str


def compose(tone: ReminderTone, f: ReminderFacts) -> ReminderDraft:
    values = {
        "company": f.company,
        "customer": f.customer,
        "greeting": f.contact or f.customer,
        "invoice": f.invoice_ref,
        "amount": fmt(f.outstanding, f.currency),
        "due": f.due_date.isoformat(),
        "days": str(abs(f.days_overdue)),
    }
    template = copy.REMINDER_TEMPLATES[tone.value]
    return ReminderDraft(
        tone=tone,
        subject=template["subject"].format(**values),
        body=template["body"].format(**values),
    )
