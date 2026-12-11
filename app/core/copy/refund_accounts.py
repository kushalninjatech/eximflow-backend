"""#880 refund account status on company bank accounts (SET-04, INC-04)."""

from __future__ import annotations

from typing import Final

REFUND_ACCOUNTS: Final[dict[str, str]] = {
    "not_in_pack": (
        "Refunds in this entity's country aren't paid into a registered account, so there's no "
        "refund status to record."
    ),
    "currency": (
        "Only a {currency} account can be the {label}. Set this {account_currency} account to "
        "'not registered' or choose another account."
    ),
    "checked_on": "The date you checked can't be after today ({today}).",
    "summary": "Refund status of {label} set to {status}",
    "event_label": "Refund account status changed",
    "because": "refund account {label} marked {status}",
    "because_changed": "bank details of {label} changed",
    "because_archived": "bank account {label} archived",
}

REFUND_ACCOUNT_STATUS_LABELS: Final[dict[str, str]] = {
    "none": "not registered",
    "registered": "registered",
    "validated": "validated",
    "not_validated": "not validated",
}


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
