"""#881 IGST refund pre-check blockers: a claim whose uploaded tax return disagrees with, or lacks,
its export declaration. Pack-neutral: the return's name and the fixes come from the pack."""

from __future__ import annotations

from typing import Final

TAX_RETURN_BLOCKERS: Final[dict[str, str]] = {
    "mismatch": (
        "{name} for {period} doesn't match this export declaration, so the refund will be held. "
        "{fixes}"
    ),
    "missing": (
        "{name} for {period} has no line for declaration {number}, so the refund will be held. "
        "Report the export in that return, or amend it in a later one."
    ),
    "rechecked": "{name} for {period} uploaded",
}

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
