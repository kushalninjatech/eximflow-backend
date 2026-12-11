"""South Korea (KR)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
)
from app.packs.kr.facts import (
    CALENDAR,
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.kr.identity import BRN, CORPORATE_REGISTRATION_NUMBER, REGISTRATIONS

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT

PACK = CountryPack(
    code="KR",
    name="South Korea",
    default_currency="KRW",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="HSK", import_digits=(10,)),
    tax_ids=(BRN, CORPORATE_REGISTRATION_NUMBER),
    registrations=REGISTRATIONS,
    declarations=(
        DeclarationType("EXPORT_DECLARATION", "Export declaration (수출신고)", EXPORT, "UNI-PASS"),
        DeclarationType("IMPORT_DECLARATION", "Import declaration (수입신고)", IMPORT, "UNI-PASS"),
    ),
    incentive_programs=(
        IncentiveProgram(
            "DRAWBACK",
            "Customs duty drawback (individual / simplified)",
            kind=ProgrammeKind.DRAWBACK,
        ),
        IncentiveProgram("BONDED_FACTORY", "Bonded factories", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram(
            "FEZ_FTZ", "Free economic / free trade zones", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("UNI-PASS",),
    notes=(
        "Companies set their fiscal year in the articles; the calendar year is typical.",
        "Importers also hold a customs clearance unique code (통관고유부호).",
    ),
    sources=("https://unipass.customs.go.kr/",),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    calendar=CALENDAR,
    residency=RESIDENCY,
)
