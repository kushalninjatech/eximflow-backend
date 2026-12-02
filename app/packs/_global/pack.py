"""`_global`: HS-6, Incoterms 2020, UCP 600 and generic documents; no national tax ids."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    TRADE_RECORD_TYPES,
    CountryPack,
    DeclarationType,
    DocumentDeclaration,
    RecordRetention,
    TariffSchedule,
)

# Printed on every commercial invoice unless a country pack replaces it (ADR 0124). Generic
# wording, so it is translated through the label catalog (`declarations.ci_true_and_correct`).
DOCUMENT_DECLARATIONS = (
    DocumentDeclaration(
        code="global.ci.true_and_correct",
        document_types=frozenset({"CI"}),
        text=(
            "We declare that this invoice shows the actual price of the goods described and that"
            " all particulars are true and correct."
        ),
        directions=(TradeDirection.EXPORT, TradeDirection.IMPORT),
        label="declarations.ci_true_and_correct",
    ),
)

PACK = CountryPack(
    code="_global",
    name="Global default",
    default_currency="USD",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="HS", import_digits=(6,), national_chapters=False),
    declarations=(
        DeclarationType("EXPORT_DECLARATION", "Export declaration", TradeDirection.EXPORT),
        DeclarationType("IMPORT_DECLARATION", "Import declaration", TradeDirection.IMPORT),
    ),
    notes=(
        "Used for any country without its own pack: HS 6-digit codes, Incoterms 2020, "
        "commercial invoice, packing list, non-preferential certificate of origin, BL/AWB, "
        "insurance and letters of credit under UCP 600.",
        "Tenants set their own base currency and fiscal year; USD/January are only defaults.",
    ),
    sources=("https://www.wcoomd.org/en/topics/nomenclature/overview.aspx",),
    # Conservative default where no deep pack says otherwise. TODO(verify): legal review per
    # jurisdiction before relying on it; packs override.
    record_retention=RecordRetention(
        years=7,
        document_types=TRADE_RECORD_TYPES,
        basis="Commercial invoices, customs, transport and payment records: 7 years (default).",
    ),
    document_declarations=DOCUMENT_DECLARATIONS,
)
