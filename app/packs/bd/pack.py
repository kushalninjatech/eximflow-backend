"""Bangladesh (BD)."""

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
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
)
from app.packs.bd.facts import (
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# VAT & SD Act 2012 BIN: 9-digit core (8 serial + check digit, algorithm unpublished) + 4-digit
# VAT division code; older 9-digit forms still appear.
BIN_RE = re.compile(r"\d{9}(?:\d{4})?")
ETIN_RE = re.compile(r"\d{12}")


def validate_bin(raw: str) -> Result[str]:
    return check_tax_id(raw, name="BIN", hint="13 digits (9 + 4)", pattern=BIN_RE)


def validate_etin(raw: str) -> Result[str]:
    return check_tax_id(raw, name="e-TIN", hint="12 digits", pattern=ETIN_RE)


PACK = CountryPack(
    code="BD",
    name="Bangladesh",
    default_currency="BDT",
    fiscal_year_start_month=7,
    # TODO(verify): whether a statistical suffix follows the 8-digit H.S. code on declarations.
    tariff=TariffSchedule(name="Bangladesh Customs Tariff", import_digits=(8,)),
    tax_ids=(
        TaxIdType(
            "BIN",
            "Business Identification Number (VAT)",
            validate_bin,
            checksum=ChecksumStatus.NONE,
            hint="13 digits (9 + 4)",
        ),
        TaxIdType(
            "ETIN",
            "e-TIN (taxpayer identification number)",
            validate_etin,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "12 digits",
        ),
    ),
    declarations=(
        DeclarationType("BILL_OF_EXPORT", "Bill of export", EXPORT, "ASYCUDA World"),
        DeclarationType("BILL_OF_ENTRY", "Bill of entry", IMPORT, "ASYCUDA World"),
    ),
    incentive_programs=(
        IncentiveProgram("BONDED_WAREHOUSE", "Bonded warehouse", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram("DRAWBACK", "Duty drawback (DEDO)", kind=ProgrammeKind.DRAWBACK),
        IncentiveProgram("CASH_INCENTIVE", "Export cash incentives", kind=ProgrammeKind.INCENTIVE),
        IncentiveProgram(
            "EPZ", "Export processing zones / economic zones", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("ASYCUDA World", "Bangladesh Single Window"),
    notes=(
        "Income year July-June is mandatory (Income Tax Act 2023); banks, insurers and "
        "financial institutions use the calendar year.",
        "Export cash incentives are being phased down ahead of LDC graduation.",
    ),
    sources=(
        "https://taxsummaries.pwc.com/bangladesh/corporate/tax-administration",
        "https://nbr.gov.bd/information-library/itbd/920/bangladesh-customs",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    residency=RESIDENCY,
)
