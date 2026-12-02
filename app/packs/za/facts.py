"""South Africa: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (South Africa rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import (
    Deadline,
    Destination,
    EvidenceRule,
    Residency,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)

IN_30: Final = "https://www.sars.gov.za/lapd-intr-in-2012-30-documentary-proof-movable-goods-consignment-address-export-country/"
IN_31: Final = "https://www.sars.gov.za/legal-intr-in-31-documentary-proof-required-for-the-zero-rating-of-goods-or-services/"
# Official proof (customs declaration and acquittal) and commercial proof (zero-rated tax invoice,
# contract or order, transport document for the mode, proof of payment).
EXPORT_PROOF: Final = ("CUSTOMS_DEC", "CI", "PO", "BL", "SWB", "AWB", "CMR", "PAYMENT_ADVICE")

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Direct export, zero-rated",
        applies_when="Goods the vendor consigns or delivers to the recipient at an address in an "
        "export country",
        legal_basis="VAT Act s.11(1)(a); SARS Interpretation Notes 30 and 31",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        evidence=EvidenceRule(
            documents=EXPORT_PROOF,
            deadline=Deadline(
                start=StartEvent.EARLIER_OF_INVOICE_OR_PAYMENT,
                days=90,
                rule=(
                    "Goods exported within 90 days of the earlier of the invoice or payment, with "
                    "the documentary proof obtained within 90 days"
                ),
            ),
            consequence=(
                "Without the proof, output tax is accounted for; it can be reclaimed within "
                "5 years once the proof is obtained."
            ),
            provenance=verified(IN_30, IN_31),
        ),
        provenance=verified(IN_30, IN_31),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="EXPORT_PROOF",
        name="Documentary proof of export",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="VAT Act s.55 read with Tax Administration Act s.29",
        document_types=EXPORT_PROOF,
        provenance=to_verify(
            IN_30,
            what=(
                "The 5 years are verified; their start is not stated in the research, so the end "
                "of the calendar year is assumed."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("eu-1",))
