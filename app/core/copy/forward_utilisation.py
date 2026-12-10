"""#240 forward utilisation (ADR 0373)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.fx_contracts import FX_CONTRACT_EVENTS, FX_CONTRACTS

FX_CONTRACTS.update(
    {
        "exceeds_forward_balance": "That's more than the {balance} left on this forward contract.",
        "payment_not_found": "We couldn't find that receipt.",
        "payment_currency_mismatch": (
            "That receipt is in {payment}, but this forward contract sells {base}."
        ),
        "exceeds_payment": "That's more than the {left} still free on that receipt.",
        "rollover_date": "Roll over to a date after the current maturity, {date}.",
        "fx_contract_utilise_date": "The utilisation date can't be before the booking date.",
        "utilisation_not_found": "We couldn't find that utilisation on this forward contract.",
        "utilised": "Forward {ref}: {amount} utilised at {rate}",
        "rolled_over": "Forward {ref} rolled over to {date} at {rate}",
        "utilisation_undone": "Forward {ref}: utilisation of {amount} undone: {reason}",
    }
)
FX_CONTRACT_EVENTS.update(
    {
        "fx_contract.utilised": "Forward contract utilised",
        "fx_contract.rolled_over": "Forward contract rolled over",
        "fx_contract.utilisation_undone": "Forward contract utilisation undone",
    }
)
