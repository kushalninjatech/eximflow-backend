"""#297 relief ledgers (ADR 0376)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import SUBJECT_LABELS

LICENCES: Final[dict[str, str]] = {
    "not_found": "We couldn't find that licence.",
    "link_not_found": "We couldn't find that line on this licence.",
    "programme_not_relief": (
        "{programme} isn't a duty-relief programme in the {pack} pack. Choose one of its relief "
        "programmes."
    ),
    "licence_exists": "{programme} {number} is already recorded.",
    "licence_dates": (
        "The import validity and the export obligation due date can't be before the issue date."
    ),
    "licence_currency": "Choose an ISO 4217 currency for the licence's values.",
    "licence_field_required": "{field} can't be empty.",
    "amount_precision": "{currency} amounts can't have that many decimal places.",
    "unit_unknown": "{unit} isn't a unit we know. Use a UN/ECE unit code like KGM or MTQ.",
    "unit_not_convertible": (
        "A quantity in {unit} can't be converted to the item's unit ({item_unit})."
    ),
    "link_item_required": "Choose the licence item this import uses.",
    "link_item_unknown": "That item isn't on this licence.",
    "link_item_export": ("Exports discharge the export obligation; they don't use an import item."),
    "link_quantity_unit": "Give a quantity together with its unit.",
    "declaration_not_found": "We couldn't find that customs declaration.",
    "licence_link_duplicate": "Line {line} of {document} is already linked to this licence.",
    "licence_closed": "This licence is {status}, so it can't be changed.",
    "licence_in_use": (
        "Only a licence with nothing linked can be archived. Remove its manual lines first."
    ),
    "licence_items_in_use": (
        "Imports are linked to this licence's items, so the items can't be replaced."
    ),
    "link_from_claim": (
        "This line follows a relief claim. Change or reject the claim to change it."
    ),
    "created": "{programme} {number} recorded",
    "updated": "Licence {number} changed",
    "archived": "Licence {number} archived",
    "link_added": "{document} linked to licence {number}",
    "link_changed": "{document} on licence {number} updated from its claim",
    "link_removed": "{document} removed from licence {number}",
}
LICENCE_STATUS_LABELS: Final[dict[str, str]] = {
    "active": "Active",
    "obligation_fulfilled": "Obligation fulfilled",
    "closure_applied": "Closure applied",
    "closed": "Closed",
    "expired": "Expired",
}
LICENCE_EVENTS: Final[dict[str, str]] = {
    "licence.created": "Licence recorded",
    "licence.updated": "Licence changed",
    "licence.archived": "Licence archived",
    "licence.link_added": "Line linked to a licence",
    "licence.link_changed": "Licence line updated",
    "licence.link_removed": "Line removed from a licence",
}
SUBJECT_LABELS.update({"licence": "Licence"})


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
