"""Refund account status on the company's own bank accounts (#880).

Some authorities pay a programme's refund only into an account registered with them and validated
by their payment system (IN: the ICEGATE incentive account, validated by PFMS). A person records
what they saw on the portal; nothing is read from it. The pack names the authority
(`PayoutAccountRule`); the core says "refund account". Lowest layer: imports nothing from the app.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class RefundAccountStatus(StrEnum):
    """`none`: not registered for refunds (the default). `registered`: registered on the portal,
    validation unknown. Only an explicit `not_validated` blocks claims."""

    NONE = "none"
    REGISTERED = "registered"
    VALIDATED = "validated"
    NOT_VALIDATED = "not_validated"


# Statuses PFMS-style validation stands behind: changing the account's details voids them.
CHECKED_STATUSES: Final = frozenset(
    {RefundAccountStatus.VALIDATED, RefundAccountStatus.NOT_VALIDATED}
)
REFUND_BANK_BLOCKER: Final = "refund_bank_not_validated"
REFUND_STATUS_CHANGED: Final = "company_bank_account.refund_status_changed"  # event type
