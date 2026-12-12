"""#128 destination requirements (ADR 0285)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SHIPMENT_EVENTS

DESTINATION_REQUIREMENTS: Final[dict[str, str]] = {
    "document_code_required": "A document rule needs a document type code.",
    "document_code_not_allowed": (
        "Only document rules name a document type code; this is a {kind} rule."
    ),
    "field_required": "A {kind} rule needs {field}.",
    "field_not_allowed": "{field} is only for {owner} rules; this is a {kind} rule.",
    "pattern_invalid": "The reference pattern isn't a valid regular expression: {error}.",
    "pattern_unsafe": (
        "The reference pattern repeats a group that itself repeats, which can take very long to"
        " check. Simplify it."
    ),
    "verified_needs_https": (
        "A rule marked verified needs a source citation with an https:// link to the source."
    ),
    "effective_order": "A rule can't stop applying (effective_to) before it starts (effective_from).",
    "code_collision": (
        "Rules {first} and {second} both become requirement {code}. Change the label, type or key"
        " of one of them."
    ),
    "open": (
        "This shipment can't move past {stage} while these requirements are open: {names}. Record"
        " them or waive them with a reason first."
    ),
    "not_reference": "{code} isn't a reference this shipment has to record.",
    "reference_empty": "Enter the {label}.",
    "reference_invalid": "That doesn't look like a valid {label}. Check it and enter it again.",
}
SHIPMENT_EVENTS.update({"shipment.reference_recorded": "Reference recorded"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
