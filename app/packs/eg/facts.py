"""Egypt: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (Egypt rows)."""

from __future__ import annotations

import re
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
        reference_label="ETA UUID",
        reference_pattern=re.compile(r"[A-Za-z0-9]{26}"),
        notes=(
            'Receiver type "F" (foreigner); the receiver id is the foreign company\'s VAT id and '
            "the receiver country is not EG; the export port is optional. Zero-rated supplies are "
            "in scope.",
            "The reference is the document uuid the ETA returns for an accepted document (26 "
            "Latin alphanumeric characters); the 64-character SHA-256 uuid in the SDK belongs to "
            "e-receipts.",
        ),
        provenance=verified(
            "https://sdk.invoicing.eta.gov.eg/documents/export-invoice-v1-0/",
            # Reference label and pattern (#527): Submit Documents, acceptedDocuments uuid
            # ("Unique document ID assigned by eInvoicing. 26 Latin alphanumeric symbols", e.g.
            # TZRKK8MFZCPSTW9XCYWBMKME11); receipt FAQ: the receipt uuid is a 64-character
            # SHA-256 hex string.
            "https://sdk.invoicing.eta.gov.eg/einvoicingapi/01-submit-documents/ (read 2026-12-05)",
            "https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/ (read 2026-12-05)",
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("me-1",))
