"""`_global`: HS-6, Incoterms 2020, UCP 600 and generic documents; no national tax ids."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import CountryPack, DeclarationType, TariffSchedule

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
)
