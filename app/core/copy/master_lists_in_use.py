"""Master lists: an entry that records still use cannot be archived or have its code changed (#896)."""

from __future__ import annotations

from typing import Final

MASTER_LISTS_IN_USE: Final[dict[str, str]] = {
    "in_use": "{count} open records use {code}. Finish or change them first, then archive it.",
    "in_use_edit": (
        "{count} records use {code}, so its code and conversion can't change. "
        "Add a new entry instead."
    ),
}

from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
