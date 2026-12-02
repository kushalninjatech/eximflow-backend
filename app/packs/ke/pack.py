"""Kenya (KE)."""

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
from app.packs.ke.facts import (
    E_INVOICE,
    RESIDENCY,
)
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# A = individual, P = non-individual; the closing letter's algorithm is not published.
PIN_RE = re.compile(r"[AP]\d{9}[A-Z]")


def validate_pin(raw: str) -> Result[str]:
    return check_tax_id(raw, name="KRA PIN", hint="A or P, 9 digits, 1 letter", pattern=PIN_RE)


PACK = CountryPack(
    code="KE",
    name="Kenya",
    default_currency="KES",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="EAC Common External Tariff", import_digits=(8,)),
    tax_ids=(
        TaxIdType(
            "PIN",
            "KRA Personal Identification Number",
            validate_pin,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "A or P + 9 digits + 1 letter",
        ),
    ),
    declarations=(
        DeclarationType("EXPORT_ENTRY", "Export entry", EXPORT, "iCMS"),
        DeclarationType("IMPORT_ENTRY", "Import entry", IMPORT, "iCMS"),
    ),
    incentive_programs=(
        IncentiveProgram("EPZ", "Export processing zones", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram("SEZ", "Special economic zones", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram("MUB", "Manufacturing under bond", IMPORT, kind=ProgrammeKind.RELIEF),
        IncentiveProgram(
            "DUTY_REMISSION", "Duty remission scheme", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("KRA iCMS", "KenTrade NESWS"),
    notes=(
        "Calendar year is the default tax year; other year-ends need the Commissioner's approval. "
        "The government's year runs July-June.",
    ),
    sources=(
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/kenya-tin.pdf",
        "https://taxsummaries.pwc.com/kenya/corporate/tax-administration",
    ),
    e_invoice=E_INVOICE,
    residency=RESIDENCY,
)
