"""#47 custom units convert: the unit-code length rule (ADR 0255 decision 2, units only)."""

from __future__ import annotations

from typing import Final

MASTER_LISTS_CUSTOM_UNITS: Final[dict[str, str]] = {
    "unit_code_too_long": "A unit code can be at most {max} characters.",
}


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
