"""#333 template layouts stored as validated data."""

from __future__ import annotations

from typing import Final

TEMPLATE_LAYOUTS: Final[dict[str, str]] = {
    "layout_and_source": (
        "Send either a layout or a template source, not both: a layout writes the source itself."
    ),
    "layout_or_source": "Send a layout or a template source.",
    "layout_key_unknown": "'{key}' is not a value the {kind} block can print.",
    "layout_invalid": "The layout can't be used: {reason}",
    "reason_duplicate_block": "block id '{id}' is used twice",
    "reason_duplicate_kind": "there can be only one {kind} block",
    "reason_duplicate_item": "the {kind} block lists '{key}' twice",
    "reason_no_items": "the {kind} block takes no items",
    "reason_no_option": "the {kind} block takes no '{option}' option",
    "reason_no_align": "the {kind} block can't be aligned",
}


# Same wrapping as every copy module (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
