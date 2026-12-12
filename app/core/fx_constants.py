"""Forward contracts (ADR 0373): statuses, the maturity timer and the subject kind.

A forward contract sells `amount` of `base` (the receivable's currency) to the bank for `quote` at
`rate` (quote per 1 base) on or before `maturity_date`. EximFlow records it; nothing is booked,
cancelled or settled with a bank.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class FxContractStatus(StrEnum):
    """`booked` → (`partly_utilised` → `utilised`) | `rolled_over` | `cancelled` | `expired`.

    This module sets `booked`, `cancelled` and `expired`; utilisation and rollover set the rest."""

    BOOKED = "booked"
    PARTLY_UTILISED = "partly_utilised"
    UTILISED = "utilised"
    ROLLED_OVER = "rolled_over"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


# Contracts that still carry a balance someone can act on (cancel, expire, utilise).
OPEN_FX_CONTRACT_STATUSES: Final = frozenset(
    {FxContractStatus.BOOKED, FxContractStatus.PARTLY_UTILISED}
)
# Contracts no longer edited (409 `fx_contract_closed`).
CLOSED_FX_CONTRACT_STATUSES: Final = frozenset(
    {FxContractStatus.CANCELLED, FxContractStatus.UTILISED, FxContractStatus.EXPIRED}
)

FX_CONTRACT_SUBJECT: Final = "fx_contract"
FX_CONTRACT_SERIES: Final = "fx_contract"
# Fires the day after maturity; dedupe key `fx_contract:<id>:maturity`.
FX_CONTRACT_MATURITY_TIMER: Final = "fx_contract.maturity"


def maturity_timer_key(contract_id: object) -> str:
    return f"{FX_CONTRACT_SUBJECT}:{contract_id}:maturity"
