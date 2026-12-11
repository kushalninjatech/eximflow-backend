"""#943 origin HS editions: a worksheet whose code was amended after the agreement's edition."""

from __future__ import annotations

from app.core.copy.fta_origin_worksheets import ORIGIN

ORIGIN.update(
    {
        "origin_hs_edition_changed": (
            "HS {hs_code} changed after {edition}, the edition {agreement}'s rules are written"
            " in, so it can't be checked automatically. Ask a customs broker to check this"
            " worksheet."
        ),
    }
)

# The groups above are already wrapped by their own module; this wraps any group defined here.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
