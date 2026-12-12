"""#314 licences report (ADR 0394)"""

from __future__ import annotations

from app.core.copy.base import REPORT_DESCRIPTIONS, REPORT_TITLES

REPORT_TITLES.update({"licences": "Licence obligations"})
REPORT_DESCRIPTIONS.update(
    {
        "licences": (
            "Each duty-relief licence with the export obligation required, fulfilled and left, "
            "the share fulfilled, the obligation deadline and status, so no deadline is missed."
        )
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
