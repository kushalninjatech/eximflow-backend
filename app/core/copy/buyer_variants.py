"""#302 buyer variants

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

TEMPLATE_BUYER_VARIANTS: Final[dict[str, str]] = {
    "not_found": "Buyer variant not found.",
    "exists": "This buyer already has a variant for this document type.",
    "party_invalid": "Pick a customer or consignee in this workspace that isn't archived.",
    "template_mismatch": (
        "That template isn't a live {doc_type} template in this workspace. Pick one of this"
        " document type."
    ),
    "wording_invalid": (
        "The wording for '{slot}' {problem}. Use plain text without {{{{ }}}} or {{% %}}."
    ),
    "wording_too_long": "is longer than {limit} characters",
    "wording_syntax": "contains template syntax",
}


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
