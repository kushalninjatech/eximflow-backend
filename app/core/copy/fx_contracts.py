"""#236 fx contracts (ADR 0373)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS, TIMER_KIND_LABELS

FX_CONTRACTS: Final[dict[str, str]] = {
    "not_found": "We couldn't find that forward contract.",
    "fx_contract_dates": "The maturity date can't be before the booking date.",
    "fx_contract_cancel_date": "The cancellation date can't be before the booking date.",
    "fx_contract_currencies": (
        "Choose two different ISO 4217 currencies: the one sold forward and the one bought."
    ),
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "bank_party_not_found": "We couldn't find that bank among your parties.",
    "fx_contract_closed": "This forward contract is {status}, so it can't be changed.",
    "fx_contract_in_use": (
        "Only a booked forward contract with nothing utilised can be archived. Cancel it instead."
    ),
    "booked": "Forward {ref} booked with {bank}: {amount} at {rate}",
    "updated": "Forward {ref} changed",
    "cancelled": "Forward {ref} cancelled: {reason}",
    "expired": "Forward {ref} matured with a balance of {balance}",
    "archived": "Forward {ref} archived",
    "matured_task": "Forward {ref} matured with a balance: utilise, roll over or cancel",
    "matured_detail": (
        "{balance} of {bank}'s forward at {rate} matured on {date} and wasn't used. Utilise it "
        "against a receipt, roll it over with the bank, or cancel it at the day's spot rate."
    ),
}
FX_CONTRACT_STATUS_LABELS: Final[dict[str, str]] = {
    "booked": "Booked",
    "partly_utilised": "Partly utilised",
    "utilised": "Utilised",
    "rolled_over": "Rolled over",
    "cancelled": "Cancelled",
    "expired": "Expired",
}
FX_CONTRACT_EVENTS: Final[dict[str, str]] = {
    "fx_contract.booked": "Forward contract booked",
    "fx_contract.updated": "Forward contract changed",
    "fx_contract.cancelled": "Forward contract cancelled",
    "fx_contract.expired": "Forward contract matured with a balance",
    "fx_contract.archived": "Forward contract archived",
}
SUBJECT_LABELS.update({"fx_contract": "Forward contract"})
TIMER_KIND_LABELS.update({"fx_contract.maturity": "a forward contract reaching maturity"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
