"""United Arab Emirates (AE). Customs is run per emirate (Dubai Mirsal 2, Abu Dhabi ATLP)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.ae.facts import (
    CALENDAR,
    CT_LAW,
    DOCUMENT_LANGUAGES,
    E_INVOICE,
    RESIDENCY,
    RETENTION,
    TAX_RECORD_TYPES,
    TP_REGULATION,
)
from app.packs.ae.registrations import REGISTRATIONS
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    RecordRetention,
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
    # The corporate tax period is the financial year: the Gregorian calendar year, or the 12-month
    # period the company prepares financial statements for (FDL 47/2022 art. 57); changing it
    # needs FTA approval (art. 58).
    # TODO(verify): January as the default financial-year start for UAE companies.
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
    # --- #113 UAE identity and record keeping
    registrations=REGISTRATIONS,
    # Counted from the issue date (workspace deletion, ADR 0068): 7 years after the end of a tax
    # period of up to 12 months is at most 8 years after issue, so 8 is never earlier than the
    # longest sourced rule (corporate tax, 7 years after the tax period).
    record_retention=RecordRetention(
        years=8,
        document_types=frozenset(TAX_RECORD_TYPES),
        basis=(
            "Records and documents supporting a corporate tax return are kept 7 years following "
            "the end of the tax period they relate to (Federal Decree-Law No. 47 of 2022 art. "
            "56); other tax records 5 years (Tax Procedures Executive Regulation art. 3). "
            "Counted from the issue date, 8 years covers a tax period of up to 12 months."
        ),
        sources=(CT_LAW, TP_REGULATION),
    ),
    retention=RETENTION,
    calendar=CALENDAR,
    document_languages=DOCUMENT_LANGUAGES,
    # --- end #113
)
