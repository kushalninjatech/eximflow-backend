"""Vietnam (VN)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    RegistrationType,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
    first_valid,
)
from app.packs.vn.facts import (
    CALENDAR,
    E_INVOICE,
    NUMBERING,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.validators.checksums import weighted_sum
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# Enterprise: 10 digits; branch / dependent unit: 10 + 3 (written 0123456789-001).
MST_RE = re.compile(r"\d{2}(?!0000000)\d{8}(?:(?!000)\d{3})?")
PERSONAL_ID_RE = re.compile(r"\d{12}")


# TODO(verify): MST check digit algorithm is not in an official text
def mst_check_digit_ok(value: str) -> bool:
    """Weights 31 29 23 19 17 13 7 5 3 on digits 1-9; check = 10 - (sum mod 11), on the first
    10 digits of a 13-digit code too. Not in Circular 86/2024 (community algorithm), hence
    UNOFFICIAL: a mismatch warns, never blocks."""
    return 10 - weighted_sum(value[:9], (31, 29, 23, 19, 17, 13, 7, 5, 3)) % 11 == int(value[9])


def _mst(raw: str) -> Result[str]:
    return check_tax_id(
        raw,
        name="Tax code (MST)",
        hint="10 digits, or 10 + 3 for a branch",
        pattern=MST_RE,
        checksum=mst_check_digit_ok,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def _personal_id(raw: str) -> Result[str]:
    return check_tax_id(
        raw, name="Tax code (MST)", hint="12-digit personal ID", pattern=PERSONAL_ID_RE
    )


def validate_mst(raw: str) -> Result[str]:
    """Mã số thuế. From 1 Jul 2025 individuals and household businesses use their 12-digit
    personal ID number as tax code."""
    return first_valid(raw, _mst, _personal_id)


REGISTRATIONS = (
    # TODO(verify): VNACCS user registration and digital signature, tax code as the key
    RegistrationType(
        "VNACCS_REGISTRATION",
        "VNACCS/VCIS user registration (customs)",
        hint=(
            "the Terminal ID the customs portal gave when the company registered as a VNACCS "
            "user with its tax code and digital signature"
        ),
    ),
    RegistrationType(
        "DIGITAL_SIGNATURE",
        "Digital signature certificate (customs)",
        hint=(
            "serial number of the certificate registered with customs from a licensed provider "
            "(FPT, BKAV, VNPT-CA, Viettel-CA and others); it expires and is renewed"
        ),
        expires=True,
    ),
)

PACK = CountryPack(
    code="VN",
    name="Vietnam",
    default_currency="VND",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="Vietnam Import-Export Tariff (AHTN)", import_digits=(8,)),
    registrations=REGISTRATIONS,
    calendar=CALENDAR,
    numbering=NUMBERING,
    tax_ids=(
        TaxIdType(
            "MST",
            "Tax code (Mã số thuế)",
            validate_mst,
            TaxIdHolder.ANY,
            ChecksumStatus.UNOFFICIAL,
            "10 or 13 digits; 12 for individuals",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION",
            "Export customs declaration (tờ khai xuất khẩu)",
            EXPORT,
            "VNACCS/VCIS",
        ),
        DeclarationType(
            "IMPORT_DECLARATION",
            "Import customs declaration (tờ khai nhập khẩu)",
            IMPORT,
            "VNACCS/VCIS",
        ),
    ),
    incentive_programs=(
        IncentiveProgram(
            "PROCESSING",
            "Processing / export production duty exemption",
            IMPORT,
            kind=ProgrammeKind.RELIEF,
        ),
        IncentiveProgram(
            "DUTY_REFUND", "Import duty refund on re-export", kind=ProgrammeKind.DRAWBACK
        ),
        IncentiveProgram(
            "EPE", "Export processing enterprises and zones", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "BONDED_WAREHOUSE", "Bonded warehouses", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("VNACCS/VCIS", "Vietnam National Single Window"),
    notes=(
        "Calendar year by default; companies may start the year at a quarter start.",
        # TODO(verify): any change to MST formats under Circular 90/2026/TT-BTC.
        "Circular 90/2026/TT-BTC replaced Circular 86/2024 on tax registration from 1 Jul 2026.",
    ),
    sources=(
        "https://thuvienphapluat.vn/van-ban/Thue-Phi-Le-Phi/Circular-86-2024-TT-BTC-taxpayer-registration-648715.aspx",
        "https://www.pwc.com/vn/en/publications/news-brief/250224-new-rules-on-tax-code.html",
    ),
    tax_treatments=TAX_TREATMENTS,
    e_invoice=E_INVOICE,
    retention=RETENTION,
    residency=RESIDENCY,
)
