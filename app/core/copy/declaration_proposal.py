"""#648 shipping bill proposal (ADR 0720): the export declaration proposed from its document."""

from __future__ import annotations

from typing import Final

DECLARATION_PROPOSAL: Final[dict[str, str]] = {
    "document_not_export_declaration": (
        "Only a filed export declaration (shipping bill) can be read into a declaration. Upload "
        "it as an export declaration."
    ),
    "document_without_shipment": (
        "This export declaration isn't attached to a shipment. Attach it to the shipment it "
        "covers first."
    ),
    "document_reading": (
        "This export declaration is still being read. Propose the declaration once the reading "
        "has finished."
    ),
    "no_export_declaration_type": (
        "The country this shipment is exported from has no export declaration to propose."
    ),
    "value_unusable": (
        "The value read for this field can't be used on the declaration; check it on the "
        "document and type it."
    ),
    "line_without_description": (
        "Item {n} has no description on the document, so it was left out; add it by hand."
    ),
    "no_gstr1_line": (
        "No GSTR-1 line is uploaded for this shipping bill, so the invoice number is compared "
        "with the commercial invoice's, not with the GST invoice filed in GSTR-1."
    ),
    "gstr1_without_payment": "IGST basis (shipping bill against GSTR-1)",
    "gstr1_on_payment": "On payment of IGST",
    "gstr1_filed_without_payment": "Filed in GSTR-1 without payment of tax",
    "gstr1_igst_amount": "IGST amount (shipping bill against GSTR-1)",
    "gstr1_taxable_value": "Taxable value (shipping bill against GSTR-1)",
    "declaration_row": "Declaration item {n} (not on the invoice)",
}


# Each feature module wraps its own groups for localisation (#799).
from app.core.localization import localize_groups  # noqa: E402

localize_groups(globals())
