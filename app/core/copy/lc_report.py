"""#295 lc report (ADR 0394)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from app.core.copy.base import REPORT_DESCRIPTIONS, REPORT_TITLES

REPORT_TITLES.update({"lc": "Letters of credit"})
REPORT_DESCRIPTIONS.update(
    {
        "lc": (
            "Every letter of credit with amount, drawn and balance, latest shipment date, "
            "expiry and status, so LCs about to expire with money undrawn stand out."
        )
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
