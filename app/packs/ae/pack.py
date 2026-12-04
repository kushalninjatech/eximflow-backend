"""United Arab Emirates (AE). Customs is run per emirate (Dubai Mirsal 2, Abu Dhabi ATLP)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.ae import customs
from app.packs.ae.documents import DOCUMENT_DECLARATIONS
from app.packs.ae.facts import (
    CALENDAR,
    CT_LAW,
    CUSTOMS_VALUE_RULES,
    DOCUMENT_LANGUAGES,
    E_INVOICE,
    RESIDENCY,
    RETENTION,
    TAX_PERIOD_CHANGE,
    TAX_RECORD_TYPES,
    TAX_TREATMENTS,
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
    # The Integrated Customs Tariff (12 digits: 6 HS + 2 GCC + 4 national) is phased in from Aug
    # 2025 for GCC trade and imports; free-zone declarations other than GCC trade and exports to
    # the rest of the world keep 8 digits, and 8-digit codes stay accepted until further notice
    # (Dubai Customs Notices 10/2025 and 02/2026). The schedule takes both lengths in both
    # directions; the declaration schemas warn on the length a flow doesn't take (`customs.py`).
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
        DeclarationType(
            "EXPORT_DECLARATION",
            "Export declaration",
            EXPORT,
            "Mirsal 2 / ATLP",
            schema=customs.EXPORT_DECLARATION,
        ),
        DeclarationType(
            "IMPORT_DECLARATION",
            "Import declaration",
            IMPORT,
            "Mirsal 2 / ATLP",
            schema=customs.IMPORT_DECLARATION,
        ),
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
        # --- #126 UAE VAT: no exchange control
        # TODO(verify): that the UAE has no exchange control and no rule to repatriate or
        # surrender export proceeds (Ministry of Economy, free repatriation of profits; CBUAE,
        # open capital account), read 2026-12-04:
        # https://www.moet.gov.ae/en/-/no-income-tax-and-full-profit-transfer
        # https://centralbank.ae/media/q5aj3jyv/cbuae_working_paper_no_4.pdf
        "No exchange control and no rule to repatriate or surrender export proceeds: the dirham "
        "is pegged to the US dollar with an open capital account, and profits can be repatriated "
        "in full.",
        # --- end #126
    ),
    sources=(
        "https://taxsummaries.pwc.com/united-arab-emirates/corporate/tax-administration",
        "https://www.oecd.org/content/dam/oecd/en/topics/policy-issue-focus/aeoi/uae-tin.pdf",
    ),
    e_invoice=E_INVOICE,
    residency=RESIDENCY,
    # --- #113 UAE identity and record keeping
    registrations=REGISTRATIONS,
    # TODO(verify): workspace deletion counts from the issue date (ADR 0068), the law from the end
    # of the tax period (corporate tax, 7 years, art. 56(1)). A tax period is the financial year
    # (art. 57) but the FTA may approve a different one (art. 58), extended to at most 18 months
    # (FTA Decision 5/2023), so a record from the first day of such a period needs 8.5 years:
    # 9 years from issue covers a tax period of up to 24 months.
    record_retention=RecordRetention(
        years=9,
        document_types=frozenset(TAX_RECORD_TYPES),
        basis=(
            "Records and documents supporting a corporate tax return are kept 7 years following "
            "the end of the tax period they relate to (Federal Decree-Law No. 47 of 2022 art. "
            "56); other tax records 5 years (Tax Procedures Executive Regulation art. 3). "
            "Counted from the issue date, 9 years covers a tax period of up to 24 months (the FTA "
            "may approve one of up to 18 months, FTA Decision No. 5 of 2023)."
        ),
        sources=(CT_LAW, TP_REGULATION, TAX_PERIOD_CHANGE),
    ),
    retention=RETENTION,
    calendar=CALENDAR,
    document_languages=DOCUMENT_LANGUAGES,
    # --- end #113
    # --- #114 UAE customs
    customs_value=CUSTOMS_VALUE_RULES,
    # --- end #114
    # --- #126 UAE VAT on exports
    tax_treatments=TAX_TREATMENTS,
    document_declarations=DOCUMENT_DECLARATIONS,
    # --- end #126
)
