"""#241 bank facilities

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS, TIMER_KIND_LABELS

BANK_FACILITIES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that bank facility.",
    "drawdown_not_found": "We couldn't find that drawdown on this facility.",
    "bank_not_found": "We couldn't find that bank.",
    "party_role_mismatch": "{name} isn't recorded as a bank. Pick a party with the role bank.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "currency_locked": (
        "This facility already has drawdowns in {currency}, so its currency can't change."
    ),
    "drawdown_currency_mismatch": (
        "This facility is in {currency}; a drawdown must be in {currency} too."
    ),
    "facility_limit_exceeded": (
        "That is more than the {available} still available on this facility. Draw less, or "
        "confirm a temporary excess the bank has allowed."
    ),
    "currency_invalid": "Choose an ISO 4217 currency for the facility.",
    "review_before_sanction": "The review date can't be before the day the facility was sanctioned.",
    "due_before_drawn": "The due date can't be before the day the money was drawn.",
    "repaid_before_drawn": "The repayment date can't be before the day the money was drawn.",
    "repaid_in_future": "The repayment date can't be in the future.",
    "drawn_in_future": "The draw date can't be in the future.",
    "drawdown_already_repaid": "This drawdown was already repaid.",
    "shipment_not_found": "We couldn't find that shipment.",
    "bank_submission_not_found": "We couldn't find that bank submission.",
    "facility_has_outstanding": (
        "This facility still has {count} drawdown(s) outstanding. Record their repayment first."
    ),
    "created": "Bank facility {name} recorded: limit {limit}",
    "updated": "Bank facility {name} changed",
    "archived": "Bank facility {name} archived",
    "drawdown_created": "{facility}: {amount} drawn, due {due}",
    "drawdown_excess": (
        "{facility}: {amount} drawn above what was available ({available}); the excess was "
        "confirmed (allow_excess)."
    ),
    "drawdown_repaid": "{facility}: {amount} repaid on {date}",
    "drawdown_overdue": "{facility}: {amount} drawn on {drawn} was due on {due} and is overdue",
    "no_due_date": "no due date",
    "overdue_what": "drawdown of {amount}",
    "overdue_when": "was due on {date} and isn't repaid",
    "overdue_detail": (
        "{amount} drawn on {drawn} against {facility} was due on {due}. Repay it, or record the "
        "repayment if it has been made."
    ),
}
BANK_FACILITY_EVENTS: Final[dict[str, str]] = {
    "bank_facility.created": "Bank facility recorded",
    "bank_facility.updated": "Bank facility changed",
    "bank_facility.archived": "Bank facility archived",
    "facility_drawdown.created": "Drawdown recorded",
    "facility_drawdown.repaid": "Drawdown repaid",
    "facility_drawdown.overdue": "A drawdown is overdue",
}
SUBJECT_LABELS.update({"bank_facility": "Bank facility"})
TIMER_KIND_LABELS.update(
    {"facility_drawdown_due": "a bank facility drawdown reaching its due date"}
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
