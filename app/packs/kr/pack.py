"""South Korea (KR)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
    TaxIdType,
    check_tax_id,
)
from app.packs.kr.facts import (
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.validators.checksums import weighted_sum
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# NNN-NN-NNNNN: tax office (>= 101), business type (!= 00), serial (!= 0000), check digit.
BRN_RE = re.compile(r"\d{3}(?!00)\d{2}(?!0000)\d{4}\d")


def brn_check_digit(first9: str) -> int:
    """Weights 1 3 7 1 3 7 1 3 5 plus floor(d9·5/10); check = (10 - sum mod 10) mod 10.
    Used by Korean e-invoicing software but not published by the NTS, hence UNOFFICIAL."""
    total = weighted_sum(first9, (1, 3, 7, 1, 3, 7, 1, 3, 5)) + int(first9[8]) * 5 // 10
    return (10 - total % 10) % 10


def validate_brn(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="Business registration number",
        hint="10 digits, like 123-45-67890",
        pattern=BRN_RE,
        bad_prefix=lambda v: v[:3] if int(v[:3]) < 101 else None,
        checksum=lambda v: brn_check_digit(v[:9]) == int(v[9]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


PACK = CountryPack(
    code="KR",
    name="South Korea",
    default_currency="KRW",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="HSK", import_digits=(10,)),
    tax_ids=(
        TaxIdType(
            "BRN",
            "Business registration number",
            validate_brn,
            checksum=ChecksumStatus.UNOFFICIAL,
            hint="10 digits",
        ),
    ),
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
    residency=RESIDENCY,
)
