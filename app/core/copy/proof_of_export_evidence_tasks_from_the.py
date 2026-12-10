"""#69 proof-of-export evidence tasks from the invoice's tax treatment

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

EVIDENCE_TASKS: Final[dict[str, str]] = {
    "title": "Collect proof of export for {ref}",
    "needed": "Needed: {documents}.",
    "document": "{name} ({code})",
    "consequence": "If missing: {consequence}",
    "to_verify": "Deadline to verify: {note}",
    "verify_unknown": "the treatment was still to be verified when the invoice was issued",
    "pending": "No due date yet: it is set when the export date is recorded ({rule}).",
    "no_start": "No due date: {rule}.",
    "earlier_payment": (
        "Counted from {date}, the earlier of the invoice date and the first advance recorded for "
        "its order. A payment received before that date starts the period earlier: check the "
        "due date."
    ),
    "created": "Proof-of-export task opened for invoice {ref}",
    "due_set": "Proof-of-export due date set to {date} for invoice {ref}",
    "closed": (
        "Closed automatically: every document needed as proof of export for invoice {ref} is on "
        "shipment {shipment}."
    ),
    # --- #511 evidence alternatives
    "one_of": "And one of: {options}.",
    "one_of_only": "Needed, one of: {options}.",
    # --- end #511
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
