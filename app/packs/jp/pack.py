"""Japan (JP)."""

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
from app.packs.jp.facts import (
    ADVANCE_FILINGS,
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
CORPORATE_NUMBER_RE = re.compile(r"[1-9]\d{12}")


def corporate_number_check_digit(base12: str) -> int:
    """NTA spec: counting from the rightmost digit as position 1, odd positions weigh 1 and even
    positions 2; check = 9 - (sum mod 9). The check digit is the FIRST digit."""
    total = sum(int(d) * (2 if i % 2 else 1) for i, d in enumerate(reversed(base12)))
    return 9 - total % 9


def validate_corporate_number(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="Corporate Number",
        hint="13 digits",
        pattern=CORPORATE_NUMBER_RE,
        checksum=lambda v: corporate_number_check_digit(v[1:]) == int(v[0]),
        checksum_status=ChecksumStatus.VERIFIED,
    )


PACK = CountryPack(
    code="JP",
    name="Japan",
    default_currency="JPY",
    fiscal_year_start_month=4,
    # 9-digit statistical code (HS 6 + 3); NACCS adds a 10th digit.
    tariff=TariffSchedule(
        name="Japan statistical code", import_digits=(9, 10), export_digits=(9, 10)
    ),
    tax_ids=(
        TaxIdType(
            "CORPORATE_NUMBER",
            "Corporate Number (法人番号)",
            validate_corporate_number,
            checksum=ChecksumStatus.VERIFIED,
            hint="13 digits",
        ),
    ),
    declarations=(
        DeclarationType("EXPORT_DECLARATION", "Export declaration (輸出申告)", EXPORT, "NACCS"),
        DeclarationType("IMPORT_DECLARATION", "Import declaration (輸入申告)", IMPORT, "NACCS"),
    ),
    incentive_programs=(
        IncentiveProgram("DRAWBACK", "Duty drawback (戻し税)", kind=ProgrammeKind.DRAWBACK),
        IncentiveProgram(
            "PROCESSING_RELIEF", "Processing-trade duty relief", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "BONDED_AREA", "Bonded areas (保税地域)", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("NACCS",),
    notes=(
        "Companies choose their business year; April-March is the most common and is the "
        "government's fiscal year.",
        "Import and export statistical schedules differ.",
    ),
    sources=(
        "https://www.houjin-bangou.nta.go.jp/documents/checkdigit.pdf",
        "https://www.customs.go.jp/toukei/sankou/code/code_e.htm",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    advance_filings=ADVANCE_FILINGS,
    residency=RESIDENCY,
)
