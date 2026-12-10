"""#24 skip imported

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import TALLY_SYNC_ERRORS

TALLY_SYNC_ERRORS.update(
    {
        "imported_opening_balance": (
            "Imported as an opening balance, so it is already in your Tally books. "
            "EximFlow won't send it."
        ),
        "invoice_imported": (
            "{ref} came in as an opening balance, so post this entry in Tally by hand."
        ),
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
