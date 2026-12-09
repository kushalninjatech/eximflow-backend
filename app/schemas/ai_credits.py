"""AI credits (ADR 0702): what a usage debit did. The read schemas live with the endpoints (#710)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class CreditDebit:
    """What `CreditLedger.debit_usage` did. `duplicate` means the usage event was debited before
    (a redelivered key): the amounts are the earlier entry's. `low` / `exhausted`: the notice
    went out with this debit (once per cycle / once until the balance goes above 0)."""

    entry_id: uuid.UUID
    # Credits taken from the balance, and the part the balance could not cover.
    charged: Decimal
    unfunded: Decimal
    balance_after: Decimal
    duplicate: bool = False
    low: bool = False
    exhausted: bool = False
