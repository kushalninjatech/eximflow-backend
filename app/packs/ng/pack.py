"""Nigeria (NG)."""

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
from app.packs.ng.facts import (
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
)
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# Legacy FIRS TIN 12345678-0001 (12 digits once the dash is stripped), legacy JTB TIN 10 digits,
# NIN 11 digits, and the unified Tax ID under the Nigeria Tax Administration Act 2025.
# TODO(verify): the unified Tax ID length (reported as 13 digits, not confirmed by the NRS).
TAX_ID_RE = re.compile(r"\d{10,13}")


def validate_tax_id(raw: str) -> Result[str]:
    return check_tax_id(raw, name="Tax ID", hint="10 to 13 digits", pattern=TAX_ID_RE)


PACK = CountryPack(
    code="NG",
    name="Nigeria",
    default_currency="NGN",
    fiscal_year_start_month=1,
    tariff=TariffSchedule(name="ECOWAS Common External Tariff", import_digits=(10,)),
    tax_ids=(
        TaxIdType(
            "TAX_ID",
            "Tax ID (formerly TIN)",
            validate_tax_id,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "10 to 13 digits",
        ),
    ),
    declarations=(
        DeclarationType("NXP", "NXP export form", EXPORT),
        DeclarationType("SGD_EXPORT", "Single Goods Declaration (export)", EXPORT, "B'Odogwu"),
        DeclarationType("FORM_M", "Form M", IMPORT),
        DeclarationType("SGD_IMPORT", "Single Goods Declaration (import)", IMPORT, "B'Odogwu"),
    ),
    incentive_programs=(
        IncentiveProgram("EEG", "Export Expansion Grant", kind=ProgrammeKind.INCENTIVE),
        IncentiveProgram(
            "EPZ", "Export processing zones / free zones (NEPZA)", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "DRAWBACK", "Duty drawback / manufacture-in-bond", kind=ProgrammeKind.DRAWBACK
        ),
    ),
    customs_systems=("B'Odogwu", "Nigeria National Single Window"),
    notes=(
        "FIRS became the Nigeria Revenue Service (NRS) under the Nigeria Tax Administration Act "
        "2025; companies' CAC RC numbers become their Tax ID.",
        "Companies choose their accounting year; the government's year is the calendar year.",
    ),
    sources=(
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/nigeria-tin.pdf",
        "https://nairametrics.com/2026/05/18/nrs-introduces-unified-tax-id-system-for-all-taxable-persons-in-nigeria/",
    ),
    customs_value=CUSTOMS_VALUE_RULES,
    residency=RESIDENCY,
)
