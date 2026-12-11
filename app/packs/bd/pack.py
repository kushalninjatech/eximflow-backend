"""Bangladesh (BD)."""

from __future__ import annotations

from app.core.constants import TradeDirection
from app.packs.base import (
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    TariffSchedule,
)
from app.packs.bd.facts import (
    CALENDAR,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.bd.identity import BIN, ETIN, REGISTRATIONS, validate_bin, validate_etin

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT


PACK = CountryPack(
    code="BD",
    name="Bangladesh",
    default_currency="BDT",
    fiscal_year_start_month=7,
    # TODO(verify): whether a statistical suffix follows the 8-digit H.S. code on declarations.
    tariff=TariffSchedule(name="Bangladesh Customs Tariff", import_digits=(8,)),
    tax_ids=(BIN, ETIN),
    registrations=REGISTRATIONS,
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
    calendar=CALENDAR,
)

__all__ = ["PACK", "validate_bin", "validate_etin"]
