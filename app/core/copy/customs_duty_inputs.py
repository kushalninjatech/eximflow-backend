"""#971 bill-of-entry duty inputs (BM-114, CUS-07): issues for freight, insurance, levy rates and
origin entered on an import declaration."""

from __future__ import annotations

from app.core.copy.base import CUSTOMS_ISSUES

CUSTOMS_ISSUES.update(
    {
        "levy_rate_unknown": "{levy} has no rate to enter on this declaration.",
        "levy_rate_invalid": (
            "The rate for {levy} must be a percentage from 0 to 1000, with at most 4 decimals."
        ),
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
