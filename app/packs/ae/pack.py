"""United Arab Emirates (AE). Customs is run per emirate (Dubai Mirsal 2, Abu Dhabi ATLP)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.ae.facts import (
    E_INVOICE,
    RESIDENCY,
)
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
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
TRN_RE = re.compile(r"\d{15}")


def validate_trn(raw: str) -> Result[str]:
    """FTA Tax Registration Number: 15 digits, no published check digit.
    TODO(verify): whether every TRN starts with "100" (secondary sources disagree)."""
    return check_tax_id(raw, name="TRN", hint="15 digits", pattern=TRN_RE)


PACK = CountryPack(
    code="AE",
    name="United Arab Emirates",
    default_currency="AED",
    fiscal_year_start_month=1,
    # TODO(verify): GCC Common Customs Tariff moved to 12-digit codes in 2022; 8 still seen.
    tariff=TariffSchedule(name="GCC Common Customs Tariff", import_digits=(8, 12)),
    tax_ids=(
        TaxIdType(
            "TRN",
            "Tax Registration Number",
            validate_trn,
            checksum=ChecksumStatus.NONE,
            hint="15 digits",
        ),
    ),
    declarations=(
        DeclarationType("EXPORT_DECLARATION", "Export declaration", EXPORT, "Mirsal 2 / ATLP"),
        DeclarationType("IMPORT_DECLARATION", "Import declaration", IMPORT, "Mirsal 2 / ATLP"),
        DeclarationType("TRANSIT_DECLARATION", "Transit declaration", IMPORT),
    ),
    incentive_programs=(
        IncentiveProgram("FREE_ZONE", "Free zones (e.g. JAFZA)", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram(
            "DUTY_SUSPENSION",
            "Customs duty suspension / bonded warehouses",
            IMPORT,
            kind=ProgrammeKind.RELIEF,
        ),
        IncentiveProgram(
            "REEXPORT_REFUND", "GCC duty refund on re-export", EXPORT, kind=ProgrammeKind.DRAWBACK
        ),
    ),
    customs_systems=("Dubai Trade / Mirsal 2", "ATLP (Abu Dhabi)"),
    notes=(
        "Corporate tax period defaults to the Gregorian calendar year or the company's "
        "12-month accounting period; changes need FTA approval.",
        "Each emirate issues its own customs client / importer code.",
    ),
    sources=(
        "https://taxsummaries.pwc.com/united-arab-emirates/corporate/tax-administration",
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/uae-tin.pdf",
    ),
    e_invoice=E_INVOICE,
    residency=RESIDENCY,
)
