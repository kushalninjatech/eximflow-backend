"""Egypt: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (Egypt rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    Destination,
    EInvoiceScheme,
    Residency,
    TaxEffect,
    TaxTreatment,
    verified,
)

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when="Goods and services exported under the conditions of the Executive "
        "Regulations",
        legal_basis="VAT Law 67/2016 art. 3",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        e_invoice="ETA_E_INVOICE",
        provenance=verified(
            "https://eta.gov.eg/sites/default/files/2024-02/Law-english-no.67-2016.pdf.pdf"
        ),
    ),
)

E_INVOICE: Final = (
    EInvoiceScheme(
        code="ETA_E_INVOICE",
        name='ETA e-invoice, export invoice (document type "ei")',
        issued_through="The Egyptian Tax Authority's e-invoicing system",
        destinations=(Destination.ABROAD,),
        notes=(
            'Receiver type "F" (foreigner); the receiver id is the foreign company\'s VAT id and '
            "the receiver country is not EG; the export port is optional. Zero-rated supplies are "
            "in scope.",
        ),
        provenance=verified("https://sdk.invoicing.eta.gov.eg/documents/export-invoice-v1-0/"),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("me-1",))

# --- #498 e-invoice reference (proposal for the expert; the verified E_INVOICE row is not edited)
# TODO(verify): ETA UUID is the e-invoice reference: propose reference_label="ETA UUID" and
# reference_pattern [A-Za-z0-9]{26} for ETA_E_INVOICE. It is the document uuid the ETA returns in
# acceptedDocuments when a submission is accepted ("Unique document ID assigned by eInvoicing. 26
# Latin alphanumeric symbols", e.g. TZRKK8MFZCPSTW9XCYWBMKME11). The 64-character hash "uuid" in
# the SDK belongs to e-receipts, not invoices. Still to verify: whether the uuid can exist before
# the invoice is issued, and the submission deadline.
# Sources (read 2026-12-05): https://sdk.invoicing.eta.gov.eg/einvoicingapi/01-submit-documents/ ;
# https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/
# --- end #498
