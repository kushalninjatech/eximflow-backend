"""#324 package labels (ADR 0360)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

LABEL_SHEETS: Final[dict[str, str]] = {
    "no_packing_list": "Save the packing list before printing labels.",
    "labels_too_many": "That makes {count} labels, over the limit of {limit}. Ask for a range of"
    " packages, for example 1-500.",
    "package_range_invalid": 'The package range "{range}" can\'t be used. Write package numbers'
    " like 1-20 or 1-20,25,30-35, and use numbers the packing list has.",
    "options_not_supported": "Options are only for package labels (type LABELS).",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
