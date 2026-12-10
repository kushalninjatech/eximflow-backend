"""#306 licence obligations (ADR 0376)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import TIMER_KIND_LABELS
from app.core.copy.relief_ledgers import LICENCE_EVENTS, LICENCES

LICENCES.update(
    {
        "invalid_transition": "Licence {number} is {status}, so it can't go to {to}.",
        "licence_on_date": "The date can't be before the licence was issued.",
        "link_currency_mismatch": (
            "{document} is in {currency} and this licence is in {licence_currency}. We don't "
            "convert: link lines of a declaration in {licence_currency}."
        ),
        "declaration_not_final": (
            "{document} is {status}. Link its lines once it has been filed with its number and "
            "date."
        ),
        "declaration_no_lines": "{document} has no lines to link.",
        "declaration_line_unknown": "Line {line} isn't on {document}.",
        "declaration_line_value_missing": "Line {line} of {document} has no value to link.",
        "declaration_direction_import": (
            "Choose the licence item the import lines of {document} use."
        ),
        "transition_closure_applied": "Closure applied for licence {number}: {reference}",
        "transition_closed": "Licence {number} closed: {reference}",
        "obligation_fulfilled": "Licence {number}: the export obligation is fulfilled",
        "obligation_reopened": "Licence {number}: the export obligation is open again",
        "expired": "Licence {number} expired with the export obligation open",
    }
)
LICENCE_EVENTS.update(
    {
        "licence.obligation_fulfilled": "Export obligation fulfilled",
        "licence.closure_applied": "Closure applied for a licence",
        "licence.closed": "Licence closed",
        "licence.expired": "Licence expired",
        "licence.date_due": "A licence date is coming up",
    }
)
# Texts of the reminder timers: the task (stored), and the notification (in the member's language).
LICENCE_TIMERS: Final[dict[str, str]] = {
    "import_task": "Imports under licence {number} ({programme}) end {date}",
    "import_detail": (
        "Imports under this licence are valid until {date} ({days} days). Bring in what you "
        "still need before then."
    ),
    "import_what": "import validity",
    "import_when": "ends in {days} days ({date})",
    "obligation_task": "Export obligation of licence {number} ({programme}) is due {date}",
    "obligation_detail": (
        "{remaining} of the export obligation is still open and it is due on {date} ({days} "
        "days). Link the export declarations that discharge it."
    ),
    "obligation_what": "export obligation",
    "obligation_when": "is due in {days} days ({date})",
    "closing_task": "Close licence {number} ({programme}) by {date}",
    "closing_detail": "The closing application for this licence is due on {date} ({days} days).",
    "closing_what": "closing application",
    "closing_when": "is due in {days} days ({date})",
    "expired_task": "Licence {number} ({programme}) expired with the export obligation open",
    "expired_detail": (
        "The export obligation of {remaining} wasn't met by {date}. Check with your adviser what "
        "the authority requires now."
    ),
    "expired_what": "export obligation",
    "expired_when": "wasn't met by {date}: the licence has expired",
}
TIMER_KIND_LABELS.update(
    {
        "licence_import_validity": "a licence's import validity ending",
        "licence_obligation_due": "a licence's export obligation falling due",
        "licence_closing_due": "a licence's closing application falling due",
    }
)
