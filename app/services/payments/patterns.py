"""Each buyer's payment pattern, learned from settled invoices (BUILD_PROMPT §8.10:
"usually pays 4 days late"). Pure; the collections service feeds it history."""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

MIN_SAMPLES = 3
WINDOW = 12
ON_TIME_DAYS = Decimal(1)


class PatternKind(StrEnum):
    NOT_ENOUGH_HISTORY = "not_enough_history"
    EARLY = "early"
    ON_TIME = "on_time"
    LATE = "late"


@dataclass(frozen=True)
class Settled:
    due_date: date
    paid_on: date


@dataclass(frozen=True)
class PaymentPattern:
    kind: PatternKind
    sample_size: int
    average_days_late: Decimal | None = None  # one decimal; negative = early
    median_days_late: int | None = None
    on_time_share: Decimal | None = None  # 0..1, paid on or before the due date

    @property
    def typical_days(self) -> int:
        """Whole days for display and for the expected payment date."""
        if self.average_days_late is None:
            return 0
        return int(self.average_days_late.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def payment_pattern(
    history: Iterable[Settled], *, min_samples: int = MIN_SAMPLES, window: int = WINDOW
) -> PaymentPattern:
    """From the most recent `window` settled invoices (by due date)."""
    recent = sorted(history, key=lambda s: s.due_date, reverse=True)[:window]
    if len(recent) < min_samples:
        return PaymentPattern(PatternKind.NOT_ENOUGH_HISTORY, len(recent))
    late = [(s.paid_on - s.due_date).days for s in recent]
    average = (Decimal(sum(late)) / len(late)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    on_time = (Decimal(sum(1 for d in late if d <= 0)) / len(late)).quantize(Decimal("0.01"))
    if abs(average) < ON_TIME_DAYS:
        kind = PatternKind.ON_TIME
    elif average > 0:
        kind = PatternKind.LATE
    else:
        kind = PatternKind.EARLY
    return PaymentPattern(
        kind=kind,
        sample_size=len(recent),
        average_days_late=average,
        median_days_late=int(statistics.median_low(late)),
        on_time_share=on_time,
    )


def expected_payment_date(due: date, pattern: PaymentPattern) -> date:
    """When this buyer will probably pay an invoice due on `due`."""
    if pattern.kind is PatternKind.NOT_ENOUGH_HISTORY:
        return due
    return due + timedelta(days=pattern.typical_days)
