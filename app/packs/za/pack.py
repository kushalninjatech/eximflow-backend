"""South Africa (ZA)."""

from __future__ import annotations

import re

from app.core.constants import TradeDirection
from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    DeclarationType,
    IncentiveProgram,
    ProgrammeKind,
    RecordRetention,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
)
from app.packs.za import customs as za_customs
from app.packs.za.facts import (
    CALENDAR,
    CUSTOMS_RECORDS,
    CUSTOMS_VALUE_RULES,
    RESIDENCY,
    RETAINED_RECORD_TYPES,
    RETENTION,
    SARS_RECORDS,
    TAA,
    TAX_TREATMENTS,
)
from app.packs.za.payments import PARAMETERS, REALISATION
from app.packs.za.programmes import PROGRAMMES
from app.packs.za.registrations import REGISTRATIONS
from app.packs.za.registrations import SOURCES as REGISTRATION_SOURCES
from app.validators.checksums import luhn_valid
from app.validators.result import Result

EXPORT, IMPORT = TradeDirection.EXPORT, TradeDirection.IMPORT
# SARS FAQ: an ITR14 is submitted within 12 months after the company's financial year end
# (accessed 2026-12-04).
ITR14_DUE = "https://www.sars.gov.za/faq/faq-when-must-the-itr14-return-be-submitted-to-sars"
# SARS Interpretation Note 90 (issue 3, 24 June 2025) §4.1, "financial year" and "year of
# assessment" of a company (accessed 2026-12-04).
FISCAL_YEAR_NOTE = (
    "https://www.sars.gov.za/legal-intr-in-90-yoa-company-accounts-accepted-to-date-other-than-"
    "last-day-of-companys-financial-year"
)
VAT_RE = re.compile(r"4\d{9}")
INCOME_TAX_RE = re.compile(r"[01239]\d{9}")


def validate_vat(raw: str) -> Result[str]:
    """SARS VAT vendor number: 10 digits starting with 4. The Luhn check is reported by
    secondary sources but not stated by SARS for VAT numbers, hence UNOFFICIAL."""
    return check_tax_id(
        raw,
        name="VAT number",
        hint="10 digits starting with 4",
        pattern=VAT_RE,
        checksum=luhn_valid,
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )


def validate_income_tax_reference(raw: str) -> Result[str]:
    """SARS income tax reference: 10 digits starting 0, 1, 2, 3 or 9; modulus 10 (Luhn) check
    per the SARS external BRS."""
    return check_tax_id(
        raw,
        name="Income tax reference number",
        hint="10 digits starting with 0, 1, 2, 3 or 9",
        pattern=INCOME_TAX_RE,
        checksum=luhn_valid,
        checksum_status=ChecksumStatus.VERIFIED,
    )


PACK = CountryPack(
    code="ZA",
    name="South Africa",
    default_currency="ZAR",
    # TODO(verify): the default fiscal year starts in March: a company's year of assessment is its
    # financial year, which ends on the last day of February unless the Commissioner approves
    # another date (Income Tax Act s.1(1); `FISCAL_YEAR_NOTE`).
    fiscal_year_start_month=3,
    # TODO(verify): tariff lines carry a check digit ("CD" column) after the 8 digits; its
    # algorithm is not implemented, so 9-digit codes are accepted on shape only.
    tariff=TariffSchedule(name="Customs and Excise Act Schedule 1", import_digits=(8, 9)),
    tax_ids=(
        TaxIdType(
            "VAT",
            "VAT registration number",
            validate_vat,
            checksum=ChecksumStatus.UNOFFICIAL,
            hint="10 digits starting with 4",
        ),
        TaxIdType(
            "INCOME_TAX",
            "Income tax reference number",
            validate_income_tax_reference,
            TaxIdHolder.ANY,
            ChecksumStatus.VERIFIED,
            "10 digits",
        ),
    ),
    declarations=(
        # #166: SARS goods declaration schemas (fields, rules, events).
        DeclarationType(
            "EXPORT_DECLARATION",
            "Customs declaration, export (SAD500)",
            EXPORT,
            "SARS customs",
            schema=za_customs.EXPORT_DECLARATION,
        ),
        DeclarationType(
            "IMPORT_DECLARATION",
            "Customs declaration, import (SAD500)",
            IMPORT,
            "SARS customs",
            schema=za_customs.IMPORT_DECLARATION,
        ),
    ),
    incentive_programs=(
        # #167: the Schedule 4 rebate and Schedule 5 drawback, sourced (same codes as before).
        *PROGRAMMES,
        IncentiveProgram("SEZ", "Special economic zones", IMPORT, kind=ProgrammeKind.RELIEF),
    ),
    customs_systems=("SARS eFiling (customs)",),
    notes=(
        "Companies choose their financial year; a February year-end (March start) is common. "
        "The government's year starts 1 April.",
        "Importers and exporters register for a customs client number.",
    ),
    sources=(
        "https://www.sars.gov.za/wp-content/uploads/Docs/3rdParty/SARS_External-BRS-Insurance-Payments-INS_v1.0.3.pdf",
        "https://www.sars.gov.za/legal-lprim-ce-sch1p1chpt1-to-99-schedule-no-1-part-1-chapters-1-to-99",
        *REGISTRATION_SOURCES,  # #159: the customs client number's shape
        FISCAL_YEAR_NOTE,  # #159: the default fiscal year
    ),
    tax_treatments=TAX_TREATMENTS,
    retention=RETENTION,
    residency=RESIDENCY,
    registrations=REGISTRATIONS,
    calendar=CALENDAR,
    realisation=REALISATION,  # #167: exchange control on export proceeds (ADR 0331)
    parameters=PARAMETERS,  # #167
    customs_value=CUSTOMS_VALUE_RULES,  # #166: FOB; import VAT on the added tax value
    # TODO(verify): workspace deletion counts from the issue date, the Tax Administration Act from
    # the submission of the return: 5 years after an ITR14 filed within its 12 months, for a
    # financial year of at most 12 months, is at most 7 years after the record's issue.
    record_retention=RecordRetention(
        years=7,
        # The tax records plus the customs and export-proof rows' types (packing lists, orders).
        document_types=RETAINED_RECORD_TYPES,
        basis=(
            "Tax records are kept 5 years from the date the return for the tax period was "
            "submitted (Tax Administration Act s.29(3)(a)), customs records 5 years from "
            "importation or exportation (Customs and Excise Act s.101); counted from the issue "
            "date, 7 years covers a company's income tax return filed within 12 months after a "
            "financial year of up to 12 months."
        ),
        sources=(TAA, SARS_RECORDS, CUSTOMS_RECORDS, ITR14_DUE),
    ),
)
