"""#949 primary GSTIN follow-ups: only a GSTIN can be the primary registration."""

from __future__ import annotations

from app.core.copy.base import COMPANY

COMPANY.update(
    {
        "primary_only_for_gstin": "Only a GSTIN can be marked as primary.",
        "registration_unmarked_primary": ("{name} {number} is no longer the primary registration"),
    }
)

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
