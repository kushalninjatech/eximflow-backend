"""Insurance policies (ADR 0354): kinds, the computed status, clauses and buyer-limit statuses."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final


class PolicyKind(StrEnum):
    MARINE_OPEN = "marine_open"
    MARINE_SINGLE = "marine_single"
    CREDIT = "credit"


MARINE_KINDS: Final = frozenset({PolicyKind.MARINE_OPEN, PolicyKind.MARINE_SINGLE})


class PolicyStatus(StrEnum):
    """Computed from the validity dates and today in the tenant's time zone; never stored."""

    UPCOMING = "upcoming"
    ACTIVE = "active"
    EXPIRING = "expiring"
    EXPIRED = "expired"


class MarineClause(StrEnum):
    ICC_A = "icc_a"
    ICC_B = "icc_b"
    ICC_C = "icc_c"
    ICC_AIR = "icc_air"
    WAR = "war"
    STRIKES = "strikes"


class DeductibleKind(StrEnum):
    AMOUNT = "amount"
    PERCENT = "percent"


class BuyerLimitStatus(StrEnum):
    APPROVED = "approved"
    PENDING = "pending"
    REFUSED = "refused"
    CANCELLED = "cancelled"


# A policy with this many days or fewer left (today included) is `expiring`.
EXPIRING_DAYS: Final = 30
SUBJECT: Final = "insurance_policy"


def compute_status(today: date, valid_from: date, valid_to: date) -> PolicyStatus:
    if today < valid_from:
        return PolicyStatus.UPCOMING
    if today > valid_to:
        return PolicyStatus.EXPIRED
    if (valid_to - today).days <= EXPIRING_DAYS:
        return PolicyStatus.EXPIRING
    return PolicyStatus.ACTIVE
