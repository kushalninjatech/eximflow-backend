"""#325 legalisation (ADR 0361)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import TIMER_KIND_LABELS

LEGALISATION: Final[dict[str, str]] = {
    "shipment_not_found": "We couldn't find that shipment in this workspace.",
    "not_found": "We couldn't find that legalisation job on this shipment.",
    "step_not_found": "We couldn't find that step on this legalisation job.",
    "document_foreign": "Only documents of this shipment can be legalised on it.",
    "steps_required": "None of these documents has a legalisation rule on the buyer, so add the"
    " steps yourself.",
    "steps_locked": "The steps can't be replaced once one of them has moved. Edit the step"
    " instead.",
    "step_transition_invalid": "That step can't move to {to} while it is {current}.",
    "step_out_of_order": "Finish the previous step before submitting this one.",
    "step_reopen_blocked": "Reopen the later steps first: one of them has already started.",
    "reason_required": "Say why the authority rejected this step.",
    "step_dates_invalid": "The dates don't fit the step's status, or it finished before it was"
    " submitted.",
    "currency_unknown": "That isn't a currency we can record a fee in.",
    "fee_precision": "That fee has more decimals than the currency allows.",
    "reminder_task": "Legalisation for {ref} is needed by {date}",
    "reminder_detail": "{open} of {total} legalisation steps are not finished. Chase the next one"
    " with its authority.",
}

LEGALISATION_STEP_LABELS: Final[dict[str, str]] = {
    "chamber_of_commerce": "Chamber of commerce",
    "ministry_of_foreign_affairs": "Ministry of foreign affairs",
    "apostille": "Apostille",
    "embassy": "Embassy",
    "consulate": "Consulate",
    "notary": "Notary",
    "other": "Other authority",
}

LEGALISATION_EVENTS: Final[dict[str, str]] = {
    "legalisation.created": "Legalisation started",
    "legalisation.updated": "Legalisation changed",
    "legalisation.step_updated": "Legalisation step updated",
    "legalisation.status_changed": "Legalisation status changed",
    "legalisation.archived": "Legalisation archived",
    "legalisation.reminder": "Legalisation deadline approaching",
}
TIMER_KIND_LABELS.update({"legalisation.needed_by": "a legalisation job's needed-by date"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
