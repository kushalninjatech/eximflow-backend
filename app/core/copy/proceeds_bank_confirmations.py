"""#884 the bank's own view of an export shipping bill (RLS-01). Pack-neutral: the IN words
("EDPMS", "AD bank") come from the frontend's pack labels."""

from __future__ import annotations

from typing import Final

PROCEEDS_BANK_CONFIRMATIONS: Final[dict[str, str]] = {
    "bank_confirmation_not_found": "No bank confirmation is recorded for this shipping bill.",
    "bank_confirmation_date": "The date you checked with the bank can't be after today.",
    "already_recorded": (
        "Someone recorded the bank's view of this shipping bill just now. Reload and try again."
    ),
    "audit_summary": "Bank shows shipping bill {number} {status} (checked {date})",
    "status_open": "open",
    "status_closed": "closed",
    "event_label": "Bank view of a shipping bill recorded",
}


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
