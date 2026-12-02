"""Nigeria: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/middle-east-africa.md (Nigeria rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import CustomsValueRule, Residency, ValueBasis, verified

CUSTOMS_VALUE_RULES: Final = (
    CustomsValueRule(
        basis=ValueBasis.CFR,
        description="Imports under Form M are on a CFR basis",
        legal_basis="Central Bank of Nigeria Foreign Exchange Manual (4th edition)",
        provenance=verified(
            "https://www.cbn.gov.ng/Out/2026/CCD/The%20new%20Forex%20Manual%20-%204th%20Edition.pdf"
        ),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("eu-1",))
