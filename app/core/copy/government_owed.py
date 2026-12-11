"""#866 owed by the government: the one label this view writes (everything else is money at
risk's own text)."""

from __future__ import annotations

from typing import Final

GOVERNMENT_OWED_SCRIPS_LABEL: Final = "Unused duty-credit scrips"

# Wrap this module's groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
