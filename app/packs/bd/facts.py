"""Bangladesh: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/south-asia.md (Bangladesh rows)."""

from __future__ import annotations

from typing import Final

from app.packs.base import TRADE_RECORD_TYPES
from app.packs.facts import (
    Destination,
    Residency,
    RetentionRule,
    StartEvent,
    TaxEffect,
    TaxTreatment,
    to_verify,
    verified,
)

VAT_ACT: Final = "https://bangladeshtradeportal.gov.bd/kcfinder/upload/files/Value%20Added%20Tax%20and%20Supplementary%20Duty%20Act,%202012%20English.pdf"

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when="Supply of goods for export, other than goods exported for re-import",
        legal_basis="VAT and Supplementary Duty Act 2012 s.21(1), s.23(1)",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        provenance=verified(VAT_ACT),
    ),
)

RETENTION: Final = (
    RetentionRule(
        code="VAT_RECORDS",
        name="Accounts, documents and records, customs documentation included",
        years=5,
        start=StartEvent.END_OF_CALENDAR_YEAR,
        legal_basis="VAT and Supplementary Duty Act 2012 s.107(1), (2)(d): up to 5 years, "
        "including all customs documentation on imports and exports",
        document_types=tuple(sorted(TRADE_RECORD_TYPES)),
        provenance=to_verify(
            VAT_ACT,
            what=(
                "Read in the 2012 text as enacted (later amendments not checked); the start of "
                "the period is not stated, so the end of the calendar year is assumed."
            ),
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("in-1",))
