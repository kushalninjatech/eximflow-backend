"""Japan (JP)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
    TaxIdType,
)
from app.packs.jp.corporate import (
    corporate_number_check_digit as corporate_number_check_digit,  # re-exported
)
from app.packs.jp.corporate import validate_corporate_number
from app.packs.jp.facts import (
    ADVANCE_FILINGS,
    CALENDAR,
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.jp.identity import QUALIFIED_INVOICE_ISSUER, REGISTRATIONS

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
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
        QUALIFIED_INVOICE_ISSUER,
    ),
    registrations=REGISTRATIONS,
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
        "https://www.invoice-kohyo.nta.go.jp/about-toroku/index.html",
        "https://www8.cao.go.jp/chosei/shukujitsu/gaiyou.html",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    advance_filings=ADVANCE_FILINGS,
    residency=RESIDENCY,
    calendar=CALENDAR,
)
