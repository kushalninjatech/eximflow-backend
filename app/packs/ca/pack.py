"""Canada (CA)."""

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
    TaxIdType,
    check_tax_id,
)
from app.packs.ca.customs import CAD
from app.packs.ca.customs import EXPORT_DECLARATION as EXPORT_SCHEMA
from app.packs.ca.facts import (
    ADVANCE_FILINGS,
    CALENDAR,
    CUSTOMS_VALUE_RULES,
    DOCUMENT_LANGUAGES,
    RESIDENCY,
    RETENTION,
    TAX_TREATMENTS,
)
from app.packs.ca.programmes import DRAWBACK, DUTY_DEFERRAL, EDC, PARAMETERS
from app.packs.ca.registrations import REGISTRATIONS
from app.validators.checksums import luhn_valid
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# BN9, or BN15 program account: BN9 + 2-letter program (RT, RP, RC, RM, …) + 4-digit reference.
BN_RE = re.compile(r"\d{9}(?:[A-Z]{2}\d{4})?")


def validate_bn(raw: str) -> Result[str]:
    """CRA Business Number. The 9th digit is a Luhn check digit; the CRA does not publish the
    algorithm, so a mismatch is a warning (ChecksumStatus.UNOFFICIAL)."""
    return check_tax_id(
        raw,
        name="Business Number",
        hint="9 digits, optionally + program code like RT0001",
        pattern=BN_RE,
        checksum=lambda v: luhn_valid(v[:9]),
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


PACK = CountryPack(
    code="CA",
    name="Canada",
    default_currency="CAD",
    # TODO(verify): the fiscal year defaults to the calendar year; a corporation chooses its tax
    # year (at most 53 weeks) and individuals report business income on a calendar-year basis
    # unless they elect otherwise. CRA, read 2026-12-04:
    # https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/corporations/corporation-income-tax-return/when-file-your-corporation-income-tax-return/determining-your-corporation-s-tax-year.html
    # https://www.canada.ca/en/revenue-agency/services/tax/businesses/small-businesses-self-employed-income/business-income-tax-reporting/fiscal-period-income-tax-purposes.html
    fiscal_year_start_month=1,
    tariff=TariffSchedule(
        name="Customs Tariff",
        import_digits=(10,),
        export_name="Canadian Export Classification",
        export_digits=(8,),
    ),
    tax_ids=(
        TaxIdType(
            "BN",
            "Business Number",
            validate_bn,
            checksum=ChecksumStatus.UNOFFICIAL,
            hint="9 digits (+ program account)",
        ),
    ),
    declarations=(
        DeclarationType(
            "EXPORT_DECLARATION", "Export declaration", EXPORT, "CERS", schema=EXPORT_SCHEMA
        ),
        DeclarationType("CAD", "Commercial Accounting Declaration", IMPORT, "CARM", schema=CAD),
    ),
    # --- #140 Canadian incentives: drawback, duties relief and EDC with sourced detail
    incentive_programs=(
        DRAWBACK,
        DUTY_DEFERRAL,
        EDC,
        IncentiveProgram(
            "EOPS", "Exporters of Processing Services program", kind=ProgrammeKind.RELIEF
        ),
        IncentiveProgram(
            "BONDED_WAREHOUSE", "Customs bonded warehouses", IMPORT, kind=ProgrammeKind.RELIEF
        ),
    ),
    customs_systems=("CBSA CARM Client Portal", "CERS"),
    notes=(
        "Corporations choose their fiscal period; the federal government's year starts 1 April.",
        "Since CARM became the system of record (21 Oct 2024) the CAD replaces the B3.",
        "The RM import/export program account is no longer registered (since 13 May 2024).",
        # --- #140 Canadian incentives
        # TODO(verify): Canada has no export-proceeds or exchange-control regime; no Canadian
        # primary source states it (US trade.gov Country Commercial Guide, read 2026-12-04).
        "No export-proceeds or exchange-control regime.",
    ),
    parameters=PARAMETERS,  # --- #140 Canadian incentives
    sources=(
        "https://www.canada.ca/en/revenue-agency/services/tax/businesses/topics/registering-your-business/you-need-a-business-number-a-program-account.html",
        "https://www.cbsa-asfc.gc.ca/services/carm-gcra/schedule-calendrier-eng.html",
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    customs_value=CUSTOMS_VALUE_RULES,
    advance_filings=ADVANCE_FILINGS,
    residency=RESIDENCY,
    registrations=REGISTRATIONS,
    calendar=CALENDAR,
    document_languages=DOCUMENT_LANGUAGES,
)
