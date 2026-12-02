"""Thailand: pack framework v2 facts (ADR 0230), verified ones only (Standard pack). Source:
docs/product/research/global/asean.md (Thailand rows)."""

from __future__ import annotations

from typing import Final

from app.packs.facts import Destination, Residency, TaxEffect, TaxTreatment, verified

TAX_TREATMENTS: Final = (
    TaxTreatment(
        code="EXPORT_ZERO_RATED",
        name="Export, zero-rated",
        applies_when="Exports of goods",
        legal_basis="Revenue Code (VAT): zero rate for exports",
        destinations=(Destination.ABROAD,),
        effect=TaxEffect.ZERO_RATED,
        notes=(
            'A tax invoice states "Tax invoice" prominently and shows the issuer\'s name, address '
            "and TIN, the buyer's name and address, the serial number, description, quantity and "
            "value, the VAT and the date.",
        ),
        provenance=verified("https://www.rd.go.th/english/6043.html"),
    ),
)

RESIDENCY: Final = Residency(suggested_cells=("ap-1",))
