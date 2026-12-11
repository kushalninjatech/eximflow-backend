"""#944 origin textile carve-out: chapters an agreement's value de minimis doesn't cover."""

from __future__ import annotations

from app.core.copy.fta_origin_worksheets import ORIGIN_RESULT

ORIGIN_RESULT.update(
    {
        "shift_failed_excluded": (
            "{count} non-originating input(s) don't change {level} and are worth {pct} % of the"
            " price."
        ),
        "de_minimis_excluded": (
            "{agreement} gives chapter {chapter} products no value tolerance (its textile"
            " tolerances are by weight), so every non-originating input must change {level}."
        ),
    }
)

# The groups above are already wrapped by their own module; this wraps any group defined here.
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
