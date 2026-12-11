"""#635 import LC presentations: the LC's available balance (ADR 0397 §9)."""

from __future__ import annotations

from app.core.copy.import_lc_presentations import LC_PRESENTATIONS_RECEIVED

LC_PRESENTATIONS_RECEIVED.update(
    {
        "presentation_exceeds_available": (
            "This presentation ({currency} {amount}) is more than the LC still has available "
            "({currency} {available}). Give a reason to accept it anyway."
        ),
        "accepted_over_available": (
            "Documents of presentation {reference} accepted above the LC's available balance: {reason}"
        ),
        "accept_proposed_over_available": (
            "Waiving the discrepancies of presentation {reference} sent for approval, above the "
            "LC's available balance: {reason}"
        ),
        "approval_over_available": (
            " This is {currency} {over} more than the LC still has available. Reason given: {reason}."
        ),
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
