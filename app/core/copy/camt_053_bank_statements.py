"""#249 CAMT.053 bank statements

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import PAYMENTS

PAYMENTS.update(
    {
        "statement_unsupported": "We can't import this statement: {detail}",
        "statement_invalid": "This statement file is damaged or not valid: {detail}",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
