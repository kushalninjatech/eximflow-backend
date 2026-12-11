"""#883 bank advice chase: how long the Collections desk waits for the bank's inward remittance
document of a payment before asking for it, how often it asks again, and how many payments of
one invoice it follows (ADR 0456 "Bank advice chase (#883)")."""

from __future__ import annotations

from typing import Final

# Days after the payment was realised before the first request to the bank.
BANK_ADVICE_WAIT_DAYS: Final = 7
# Days between one request (round) and the next.
BANK_ADVICE_FOLLOW_UP_DAYS: Final = 7
# Payments per invoice followed, oldest `realised_on` first.
MAX_BANK_ADVICE: Final = 5
