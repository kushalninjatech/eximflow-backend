"""Saudi Arabia (SA). ZATCA runs VAT, e-invoicing and customs; traders register on its FASAH
customs platform. Identity, tax ids, FASAH registration, calendar, residency, records language
and retention (ADR 0329); declarations, import VAT and duty, tax treatments and the e-invoice
scheme come with the SA customs and tax tickets."""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    RecordRetention,
    RegistrationType,
    TariffSchedule,
    TaxIdType,
    check_tax_id,
)
from app.packs.sa.facts import (
    CALENDAR,
    DOCUMENT_LANGUAGES,
    RECORDS_GUIDE,
    RESIDENCY,
    RETENTION,
    VAT_IR,
    VAT_RECORD_TYPES,
)
from app.validators.result import Result

# ZATCA, Electronic Invoice XML Implementation Standard v1.2 (resolution of 2023-05-19), rules
# BR-KSA-40 (seller VAT number) and BR-KSA-44 (buyer VAT number), accessed 2026-12-03.
XML_STANDARD: Final = (
    "https://zatca.gov.sa/ar/E-Invoicing/SystemsDevelopers/Documents/"
    "20230519_ZATCA_Electronic_Invoice_XML_Implementation_Standard_%20vF.pdf"
)
# SAMA rulebook, circular 42007290 (28/9/2020): the unified number starting with 7, ten digits,
# replaces the commercial registration number; accessed 2026-12-03.
UNIFIED_NUMBER: Final = "https://rulebook.sama.gov.sa/en/node/10194"
# ZATCA e-service "Register as an Importer or Exporter" on FASAH; accessed 2026-12-03.
FASAH_SERVICE: Final = "https://zatca.gov.sa/en/eServices/Pages/eServices-234.aspx"
# ZATCA Integrated Customs Tariff; accessed 2026-12-03.
TARIFF: Final = "https://zatca.gov.sa/en/RulesRegulations/Taxes/Pages/Integrated-Tarrifs.aspx"

VAT_RE: Final = re.compile(r"3\d{13}3")
CRN_RE: Final = re.compile(r"\d{10}")
UNIFIED_RE: Final = re.compile(r"7\d{9}")
VAT_HINT: Final = "15 digits, starting and ending with 3"
CRN_HINT: Final = "10 digits"
UNIFIED_HINT: Final = "10 digits starting with 7"


def validate_vat(raw: str) -> Result[str]:
    """VAT registration number (or group VAT number): 15 digits, the first and the last "3".
    TODO(verify): the VAT number shape is ZATCA's e-invoice rule BR-KSA-40, a published shape
    without a check digit; confirm ZATCA publishes no check algorithm."""
    return check_tax_id(raw, name="VAT registration number", hint=VAT_HINT, pattern=VAT_RE)


def validate_crn(raw: str) -> Result[str]:
    """Commercial registration (CR) number.
    TODO(verify): CR number length of 10 digits comes from secondary sources and the unified
    number that replaced it; the Ministry of Commerce publishes no format."""
    return check_tax_id(raw, name="Commercial registration (CR)", hint=CRN_HINT, pattern=CRN_RE)


def validate_unified(raw: str) -> Result[str]:
    """Unified national number (the "700" number) of an establishment.
    TODO(verify): the unified number shape (ten digits starting with 7) is from SAMA's circular
    42007290; confirm with the Ministry of Commerce under the 2025 Commercial Register Law."""
    return check_tax_id(
        raw, name="Unified national number (700)", hint=UNIFIED_HINT, pattern=UNIFIED_RE
    )


# TODO(verify): the FASAH registration number has no published shape; ZATCA's e-service registers
# a trader by its CR or ID number, so the number is kept as entered (CR or FASAH account id).
FASAH = RegistrationType(
    "FASAH",
    "FASAH customs registration",
    hint="the CR number or FASAH account id the trader registered with",
)

PACK = CountryPack(
    code="SA",
    name="Saudi Arabia",
    default_currency="SAR",
    # TODO(verify): the fiscal year defaults to the Gregorian calendar year; ZATCA accepts a Hijri
    # or Gregorian financial year.
    fiscal_year_start_month=1,
    # TODO(verify): the Saudi integrated tariff uses 12-digit codes for imports and exports.
    tariff=TariffSchedule(
        name="GCC Unified Customs Tariff (Saudi schedule)",
        import_digits=(12,),
        export_digits=(12,),
    ),
    tax_ids=(
        TaxIdType(
            "VAT",
            "VAT registration number",
            validate_vat,
            checksum=ChecksumStatus.NONE,
            hint=VAT_HINT,
            on_trade_documents=True,
        ),
        # The e-invoice carries one seller id, CR first (BR-KSA-08), so only the CR prints.
        TaxIdType(
            "CRN",
            "Commercial registration (CR)",
            validate_crn,
            checksum=ChecksumStatus.NONE,
            hint=CRN_HINT,
            on_trade_documents=True,
        ),
        TaxIdType(
            "UNIFIED_700",
            "Unified national number (700)",
            validate_unified,
            checksum=ChecksumStatus.NONE,
            hint=UNIFIED_HINT,
            on_trade_documents=False,
        ),
    ),
    registrations=(FASAH,),
    customs_systems=("FASAH",),
    sources=(XML_STANDARD, UNIFIED_NUMBER, FASAH_SERVICE, TARIFF, VAT_IR, RECORDS_GUIDE),
    # TODO(verify): workspace deletion counts from the issue date, the law from the end of the
    # tax period (6 years, art. 66(1)); a VAT tax period is at most 12 months, so 7 years from
    # issue is never earlier than the law (the `retention` row VAT_RECORDS keeps the 6 years).
    record_retention=RecordRetention(
        years=7,
        document_types=frozenset(VAT_RECORD_TYPES),
        basis=(
            "VAT invoices, books, records and accounting documents, including import, export and "
            "shipping documents, are kept at least 6 years from the end of the tax period they "
            "relate to (VAT Implementing Regulations art. 66(1)); counted from the issue date, "
            "7 years covers a tax period of up to 12 months."
        ),
        sources=(VAT_IR, RECORDS_GUIDE),
    ),
    retention=RETENTION,
    calendar=CALENDAR,
    residency=RESIDENCY,
    document_languages=DOCUMENT_LANGUAGES,
)
