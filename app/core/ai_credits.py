"""AI credits: one balance per workspace that metered AI usage spends (ADR 0702). Pure: no I/O.

1 credit is calibrated to about INR 1 of internal cost (model + carrier API). The rate card
(`ai_credit_rates`) is effective-dated: a new rate charges events from its `effective_from`, never
past debits. `DEFAULT_RATES` is the seeded card (migration 0704); the owner changes it later.

Amounts are exact `Decimal`s at 4 places. A debit is `quantity * credits_per_unit` rounded *up*,
and never takes a balance below zero: the part not covered is recorded as `unfunded`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
from enum import StrEnum
from typing import Final

from app.core.ai_usage import Meter

ZERO: Final = Decimal(0)
CREDIT_PLACES: Final = Decimal("0.0001")
# The low notice goes out once the balance is at or below this share of the cycle's credits.
LOW_RATIO: Final = Decimal("0.2")
# Usage of these features is recorded (ADR 0214) but never debited (owner decision, #687).
FREE_FEATURES: Final = frozenset({"onboarding_import"})
SEED_EFFECTIVE_FROM: Final = datetime(2026, 12, 1, tzinfo=UTC)
# The largest single grant or top-up (a typo guard, not a business limit).
MAX_CREDIT: Final = Decimal(1_000_000)

DEFAULT_RATES: Final[dict[Meter, Decimal]] = {
    Meter.DOCUMENT_PAGES_READ: Decimal("1"),
    Meter.MESSAGES_ANALYSED: Decimal("0.5"),
    Meter.AI_DRAFTS: Decimal("2"),
    Meter.AUTONOMOUS_ACTIONS: Decimal("0.5"),
    Meter.ASSISTANT_QUESTIONS: Decimal("2"),
    Meter.VOICE_MINUTES: Decimal("1"),
    Meter.AI_MANAGED_RECORDS: Decimal("10"),
    Meter.EXTERNAL_AGENT_CALLS: Decimal("0.5"),
    Meter.TRACKED_CONTAINERS: Decimal("20"),
}


class CreditEntryKind(StrEnum):
    """Ledger entry kinds. Mirrored by a CHECK constraint (migration 0704)."""

    # Free credits from the platform (early-access grant, the monthly grant).
    GRANT = "grant"
    # An operator added credits (often answering a workspace's request).
    TOP_UP = "top_up"
    # Metered AI usage spent credits.
    USAGE = "usage"
    # An operator corrected the balance, up or down.
    ADJUSTMENT = "adjustment"
    # Unused credits lapsed at the end of a grant cycle.
    EXPIRY = "expiry"


class CreditRequestStatus(StrEnum):
    OPEN = "open"
    GRANTED = "granted"
    DECLINED = "declined"


class CreditState(StrEnum):
    # The workspace has no credit account: usage is recorded, nothing is debited or paused.
    NOT_METERED = "not_metered"
    OK = "ok"
    LOW = "low"
    EXHAUSTED = "exhausted"


def quantize(value: Decimal) -> Decimal:
    """An amount at the ledger's 4 places, rounded up (never under-charge)."""
    return value.quantize(CREDIT_PLACES, rounding=ROUND_CEILING)


def debit_for(quantity: Decimal, rate: Decimal) -> Decimal:
    """Credits for `quantity` meter units at `rate` credits per unit, rounded up to 0.0001."""
    return quantize(quantity * rate)


def apply_debit(balance: Decimal, cost: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """`(charged, unfunded, balance_after)`: the balance pays what it can and stops at zero; the
    rest is unfunded (the platform ate that cost)."""
    available = max(balance, ZERO)
    charged = min(cost, available)
    return charged, cost - charged, available - charged


def credit_state(
    balance: Decimal | None, cycle_credited: Decimal | None, low_ratio: Decimal = LOW_RATIO
) -> CreditState:
    """`low_ratio` is the workspace's effective low line (#741's credit policy)."""
    if balance is None or cycle_credited is None:
        return CreditState.NOT_METERED
    if balance <= ZERO:
        return CreditState.EXHAUSTED
    if cycle_credited > ZERO and balance <= cycle_credited * low_ratio:
        return CreditState.LOW
    return CreditState.OK


def percent_left(balance: Decimal, cycle_credited: Decimal) -> int:
    """Whole percent of the cycle's credits left (rounded down); 0 with nothing credited."""
    if cycle_credited <= ZERO:
        return 0
    return int(max(balance, ZERO) * 100 / cycle_credited)


def request_reference(request_id: uuid.UUID) -> str:
    """A credit request's short reference, e.g. `CR-0193C1D2`."""
    return "CR-" + request_id.hex[:8].upper()
