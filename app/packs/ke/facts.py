"""Kenya: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (Kenya rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import Destination, EInvoiceScheme, Residency, verified

E_INVOICE: Final = (
    EInvoiceScheme(
        code="ETIMS",
        name="TIMS / eTIMS tax invoice",
        issued_through="KRA's TIMS or eTIMS",
        destinations=(Destination.DOMESTIC, Destination.ABROAD),
        reference_label="TIMS/eTIMS invoice number",
        notes=(
            "From May 2026 the export entry in iCMS carries the exporter's PIN and a valid "
            "TIMS/eTIMS zero-rated invoice number; only export values validated in iCMS and "
            "linked to the PIN and invoice count in the VAT return.",
        ),
        provenance=verified(
            "https://www.kra.go.ke/news-center/public-notices/2368-integration-of-the-export-process-in-icms-with-the-vat-return-in-itax"
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("eu-1",))
