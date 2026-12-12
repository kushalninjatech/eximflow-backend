"""Egypt: pack framework v2 facts (ADR 0230); facts added since the Standard pack are `to_verify`
(TICKET_STANDARD §10). Source: docs/product/research/global/middle-east-africa.md (Egypt rows)."""

from __future__ import annotations

import re
from typing import Final

from app.packs.facts import (
    Destination,
    EInvoiceScheme,
    EvidenceRule,
    Residency,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)

# ETA's English translation of the VAT Executive Regulations ("Updated on: January 15, 2023",
# Decree 24/2023 included); the Arabic text is the binding version.
VAT_REGULATIONS: Final = (
    "https://eta.gov.eg/sites/default/files/2024-02/VAT-Executive-Regulations-English.pdf"
)
VAT_REGULATIONS_EXPORT_READ: Final = (
    "VAT Executive Regulations (ETA English translation, updated 15 January 2023), arts. 5 First "
    "and 9, read 2026-12-05"
)

# Proof of export of goods (Regulations art. 5, First). Services exports (art. 5, Second) are out
# of scope: the treatment's destinations are goods abroad.
# TODO(verify): no deadline for the export certificate was found in the English Law or Regulations;
# the binding Arabic text was not read.
# TODO(verify): no consequence of missing proof was found in the English Law or Regulations; the
# binding Arabic text was not read.
EXPORT_EVIDENCE: Final = EvidenceRule(
    documents=("EXIT_CONFIRMATION",),
    provenance=to_verify(
        VAT_REGULATIONS,
        VAT_REGULATIONS_EXPORT_READ,
        what=(
            "Tax adviser, Egypt: confirm that the Customs export certificate (Form No. 13 "
            "Customs, Regulations arts. 5 First and 9; or a similar official certificate of the "
            "Customs Authority), mapped to EXIT_CONFIRMATION, is the proof of export of goods "
            "abroad, kept for five years (art. 5, First); that neither the Law nor the "
            "Regulations set a deadline for it or a consequence for missing it (none found in "
            "ETA's English translations; the binding Arabic text was not read). Services exports "
            "(art. 5, Second) are not covered."
        ),
    ),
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
        evidence=EXPORT_EVIDENCE,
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
