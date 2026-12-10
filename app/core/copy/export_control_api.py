"""#115 export-control API (ADR 0284)

Moved from `app/core/copy.py` by #799; unchanged."""

from __future__ import annotations

from typing import Final

from app.core.copy.base import EVENT_LINES, SUBJECT_LABELS

EXPORT_CONTROLS: Final[dict[str, str]] = {
    "regime_unknown": (
        "{regime} isn't an export-control list in the country packs this workspace works with."
    ),
    "code_invalid": "{code} isn't a code on the {regime} list.",
    "not_listed_with_code": (
        "A product that isn't on the {regime} list has no control code. Remove the code, or "
        "untick not listed."
    ),
    "code_missing": "Give the {regime} control code, or mark the product as not listed.",
    "classification_exists": (
        "This product already has a {regime} classification. Change that one, or archive it first."
    ),
    "classification_not_found": "That export-control classification wasn't found.",
    "document_not_found": "That document wasn't found, or it was archived.",
    "classified": "{sku} classified under {regime}: {code}",
    "reclassified": "{sku} export-control classification under {regime} changed",
    "classification_archived": "{sku} classification under {regime} archived",
    "licence_not_found": "That export licence wasn't found.",
    "licence_number_exists": "A {regime} licence numbered {number} is already recorded.",
    "entity_not_found": "That legal entity wasn't found, or it was archived.",
    "amount_precision": "{currency} amounts can't have more decimals than the currency uses.",
    "party_not_found": "That party wasn't found.",
    "product_not_found": "That product wasn't found.",
    "currency_locked": (
        "Value has already been drawn against this licence, so its currency can't change."
    ),
    "unit_locked": (
        "Quantity has already been drawn against this licence, so its unit can't change."
    ),
    "value_required": "{field} can't be empty.",
    "general_name_required": "A general licence needs its name (such as the OGEL's).",
    "validity_order": "A licence can't expire before it starts.",
    "value_cap_currency": "A value cap needs its currency.",
    "quantity_cap_unit": "A quantity cap needs its unit.",
    "licence_has_drawdowns": (
        "Shipments have drawn against this licence. Reverse those drawdowns before archiving it."
    ),
    "statement_not_found": "That end-user statement wasn't found.",
    "statement_validity_order": "A statement can't expire before it was signed.",
    "licence_created": "{regime} licence {number} recorded",
    "licence_updated": "{regime} licence {number} changed",
    "licence_archived": "{regime} licence {number} archived",
    "statement_added": "End-user statement from {party} added to licence {number}",
    "statement_archived": "End-user statement from {party} removed from licence {number}",
}
SUBJECT_LABELS.update({"export_licence": "Export licence"})
EVENT_LINES.update(
    {
        "product.export_control.classified": "Export-control classification recorded",
        "product.export_control.changed": "Export-control classification changed",
        "product.export_control.archived": "Export-control classification archived",
        "export_licence.created": "Export licence recorded",
        "export_licence.changed": "Export licence changed",
        "export_licence.archived": "Export licence archived",
    }
)


# copy.py wrapped every group defined before #338's block for localisation there; each of those
# modules wraps its own groups, so later modules import the wrapped objects (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
