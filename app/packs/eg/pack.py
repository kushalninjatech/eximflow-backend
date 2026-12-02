"""Egypt (EG)."""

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
from app.packs.eg.facts import (
    E_INVOICE,
    RESIDENCY,
    TAX_TREATMENTS,
)
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
TRN_RE = re.compile(r"\d{9}")


def validate_tax_registration_number(raw: str) -> Result[str]:
    """9 digits (often XXX-XXX-XXX, sometimes in Arabic-Indic digits); no published check
    digit."""
    return check_tax_id(raw, name="Tax registration number", hint="9 digits", pattern=TRN_RE)


PACK = CountryPack(
    code="EG",
    name="Egypt",
    default_currency="EGP",
    fiscal_year_start_month=1,
    # TODO(verify): national tariff line length (ACI guidance mentions both 8 and 10 digits).
    tariff=TariffSchedule(name="Egyptian Customs Tariff", import_digits=(8, 10)),
    tax_ids=(
        TaxIdType(
            "TRN",
            "Tax registration number",
            validate_tax_registration_number,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            "9 digits",
        ),
    ),
    declarations=(
        DeclarationType("ACI", "Advance Cargo Information (ACID)", IMPORT, "NAFEZA"),
        DeclarationType("IMPORT_DECLARATION", "Import customs declaration", IMPORT, "NAFEZA"),
        DeclarationType("EXPORT_DECLARATION", "Export customs declaration", EXPORT, "NAFEZA"),
    ),
    incentive_programs=(
        IncentiveProgram(
            "EXPORT_REBATE",
            "Export Rebate Programme (Export Development Fund)",
            kind=ProgrammeKind.INCENTIVE,
        ),
        IncentiveProgram(
            "TEMPORARY_ADMISSION", "Temporary admission", IMPORT, kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram("DRAWBACK", "Duty drawback", kind=ProgrammeKind.DRAWBACK),
        IncentiveProgram("FREE_ZONE", "Free zones and SCZone", IMPORT, kind=ProgrammeKind.RELIEF),
    ),
    customs_systems=("NAFEZA", "ACI"),
    notes=(
        "ACID (19 digits) must be obtained before shipment for imports.",
        "Companies choose their financial year (commonly December); the government's year "
        "runs July-June.",
    ),
    sources=(
        "https://www.nafeza.gov.eg/en/faq/list/ACI/150",
        "https://www.dailynewsegypt.com/2025/06/03/egypt-unveils-comprehensive-new-export-rebate-programme/",
    ),
    tax_treatments=TAX_TREATMENTS,
    e_invoice=E_INVOICE,
    residency=RESIDENCY,
)
