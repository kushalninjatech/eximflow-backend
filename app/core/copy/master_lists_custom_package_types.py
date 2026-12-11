"""#894 custom package types: the package-type code length rule (ADR 0255 decision 2 amendment)."""

from __future__ import annotations

from typing import Final

MASTER_LISTS_CUSTOM_PACKAGE_TYPES: Final[dict[str, str]] = {
    "package_type_code_too_long": "A package type code can be at most {max} characters.",
}


from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
