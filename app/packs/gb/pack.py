"""United Kingdom (GB): identity, tax ids, registrations, calendar, residency, numbering and
document languages (ADR 0325). `GB` and the alias `UK` resolve here; `XI` (Northern Ireland)
stays in the EU pack (`app/packs/registry.py`). Customs, tax treatments and retention follow in
the other GB tickets (epic #8)."""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import (
    ChecksumStatus,
    CountryPack,
    RegistrationType,
    TariffSchedule,
    TaxIdHolder,
    TaxIdType,
    check_tax_id,
    normalize_tax_id,
)
from app.packs.gb.facts import CALENDAR, DOCUMENT_LANGUAGES, NUMBERING, RESIDENCY
from app.validators.checksums import weighted_sum
from app.validators.result import Result

# Primary sources of the identity data below, all read 2026-12-03 (pack `sources` are plain URLs).
VAT_HMRC_FORMAT: Final = (
    "https://design.tax.service.gov.uk/hmrc-design-patterns/vat-registration-number/"
)
VAT_HMRC_API: Final = "https://developer.service.hmrc.gov.uk/api-documentation/docs/api/service/vat-registered-companies-api/2.0"
VAT_GD: Final = (
    "https://www.gov.uk/hmrc-internal-manuals/vat-government-and-public-bodies/vatgpb9400"
)
VAT_MOD97: Final = (
    "https://www.gov.uk/hmrc-internal-manuals/vat-agricultural-flat-rate-scheme/vatafrs2500"
)
EORI_FORMAT: Final = "https://www.gov.uk/guidance/economic-operators-registration-and-identification-eori/introduction"
EORI_DESIGN: Final = "https://design.tax.service.gov.uk/hmrc-design-patterns/eori-numbers/"
CRN_FORMAT: Final = "https://assets.publishing.service.gov.uk/media/5d08c0f340f0b6094a379078/uniformResourceIdentifiersCustomerGuide.pdf"
UTR_FORMAT: Final = (
    "https://design.tax.service.gov.uk/hmrc-design-patterns/unique-taxpayer-reference/"
)
TARIFF_DIGITS: Final = "https://www.gov.uk/guidance/using-the-harmonised-system-and-product-specific-rules-for-trade-between-the-uk-and-eu"
CT_FINANCIAL_YEAR: Final = "https://www.gov.uk/government/statistics/corporation-tax-statistics-2026/background-and-guidance-to-interpreting-corporation-tax-statistics-2026"
YEAR_END: Final = "https://www.gov.uk/change-your-companys-year-end"

# The national part after "GB": 9 digits, 12 for a branch trader (9 + a 3-digit branch), or a
# government department's "GD" + 3 digits. TODO(verify): the "HA" + 3 digits health-authority
# form other sources list; HMRC's manual gives health authorities 9-digit numbers starting 654.
VAT_RE: Final = re.compile(r"\d{9}|\d{12}|GD\d{3}")
VAT_HINT: Final = "GB + 9 digits (12 for a branch), or GBGD + 3 digits"
# 9 digits, weights 8..2 on the first seven and 10, 1 on the two check digits.
VAT_WEIGHTS: Final = (8, 7, 6, 5, 4, 3, 2, 10, 1)
# TODO(verify): GB EORI length. gov.uk says 12 digits after GB; HMRC's design pattern hint says
# "12 or 15 digits" while giving GB and XI numbers as 14 characters.
EORI_RE: Final = re.compile(r"GB\d{12}")
EORI_HINT: Final = "GB + 12 digits"
# 8 digits (England and Wales), or a 2-character prefix (SC, NI, OC, LP, R0...) + 6 digits.
CRN_RE: Final = re.compile(r"(?:\d{2}|[A-Z]{2}|R0)\d{6}")
CRN_HINT: Final = "8 characters: 8 digits, or 2 letters (SC, NI, OC...) + 6 digits"
# TODO(verify): which digits a 13-digit UTR drops; only the 10-digit form is accepted.
UTR_RE: Final = re.compile(r"\d{10}")
UTR_HINT: Final = "10 digits"


def gb_vat_check(number: str) -> bool:
    """The modulus 97 check on the first 9 digits (a 12-digit branch number adds 3 digits with no
    check). Weights 8, 7, 6, 5, 4, 3, 2 on the first seven digits and 10, 1 on the two check
    digits: the weighted sum is divisible by 97, or, for numbers of the 9755 series (from
    100 000 000), leaves 42 (the check digits were computed after adding 55). Remainder 55 is
    also accepted for those numbers, as the EU pack's XI rule and python-stdnum do. GD numbers
    carry no check digits (format only)."""
    if number.startswith("GD"):
        return True
    remainder = weighted_sum(number[:9], VAT_WEIGHTS) % 97
    if int(number[:3]) >= 100:
        return remainder in (0, 42, 55)
    return remainder == 0


def _vat_body(raw: str) -> str:
    value = normalize_tax_id(raw)
    return value[2:] if value.startswith("GB") else value


def validate_gb_vat(raw: str) -> Result[str]:
    """UK VAT registration number, normalised to "GB" + the national part.

    Format: HMRC's design pattern ("9 numbers, sometimes with 'GB' at the start"), HMRC's VAT
    check API ("a 9-digit or 12-digit number") and VATGPB9400 (government departments: "GD"
    followed by a three digit identifying number). HMRC names the "modulus 97" check for VAT
    registration numbers (VATAFRS2500) but does not publish its weights or the 9755 series, so a
    mismatch is a warning (ChecksumStatus.UNOFFICIAL)."""
    result = check_tax_id(
        raw,
        name="VAT registration number",
        hint=VAT_HINT,
        pattern=VAT_RE,
        checksum=gb_vat_check,
        checksum_status=ChecksumStatus.UNOFFICIAL,
        normalize=_vat_body,
    )
    if result.value is None:
        return result
    return Result(value="GB" + result.value, issues=result.issues)


def validate_gb_eori(raw: str) -> Result[str]:
    """GB EORI: "A GB EORI has 12 digits and the prefix 'GB'" (gov.uk EORI guidance). No check
    digit; HMRC's EORI checker confirms the number exists."""
    return check_tax_id(raw, name="EORI number", hint=EORI_HINT, pattern=EORI_RE)


def validate_crn(raw: str) -> Result[str]:
    """Companies House company number: 8 characters, digits for England and Wales companies, or a
    2-character prefix (SC Scotland, NI Northern Ireland, OC LLP, R0 pre-partition NI, ...) and 6
    digits (Companies House URI customer guide, list of company numbers and prefixes)."""
    return check_tax_id(
        raw, name="Companies House registration number", hint=CRN_HINT, pattern=CRN_RE
    )


def _utr(raw: str) -> str:
    # HMRC's design pattern accepts a "k" at the start or end of the number.
    return normalize_tax_id(raw).removeprefix("K").removesuffix("K")


def validate_utr(raw: str) -> Result[str]:
    """Self Assessment / Corporation Tax Unique Taxpayer Reference: 10 digits, with or without
    spaces, optionally starting or ending with a "k" (HMRC design pattern)."""
    return check_tax_id(
        raw, name="Unique Taxpayer Reference", hint=UTR_HINT, pattern=UTR_RE, normalize=_utr
    )


PACK = CountryPack(
    code="GB",
    name="United Kingdom",
    default_currency="GBP",
    # TODO(verify): the fiscal year start. Companies choose their accounting reference date; the
    # corporation tax financial year runs 1 April to 31 March.
    fiscal_year_start_month=4,
    tariff=TariffSchedule(
        name="UK Global Tariff",
        import_digits=(10,),
        export_name="UK Trade Tariff (export commodity codes)",
        export_digits=(8,),
    ),
    tax_ids=(
        TaxIdType(
            "VAT",
            "VAT registration number",
            validate_gb_vat,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.UNOFFICIAL,
            VAT_HINT,
            on_trade_documents=True,
        ),
        TaxIdType(
            "CRN",
            "Companies House registration number",
            validate_crn,
            TaxIdHolder.BUSINESS,
            ChecksumStatus.NONE,
            CRN_HINT,
        ),
        TaxIdType(
            "UTR",
            "Unique Taxpayer Reference",
            validate_utr,
            TaxIdHolder.ANY,
            ChecksumStatus.NONE,
            UTR_HINT,
            on_trade_documents=False,
        ),
    ),
    registrations=(
        RegistrationType(
            "EORI",
            "EORI number",
            validate_gb_eori,
            hint=EORI_HINT,
            on_trade_documents=True,
        ),
    ),
    notes=(
        "Companies choose their accounting reference date (year end); the corporation tax "
        "financial year runs 1 April to 31 March, the default here.",
        "Northern Ireland (XI) follows EU VAT rules on goods and is served by the EU pack.",
        "If you are VAT registered, the first 9 digits of your GB EORI are your VAT number.",
    ),
    sources=(
        VAT_HMRC_FORMAT,
        VAT_HMRC_API,
        VAT_GD,
        VAT_MOD97,
        EORI_FORMAT,
        EORI_DESIGN,
        CRN_FORMAT,
        UTR_FORMAT,
        TARIFF_DIGITS,
        CT_FINANCIAL_YEAR,
        YEAR_END,
    ),
    calendar=CALENDAR,
    residency=RESIDENCY,
    document_languages=DOCUMENT_LANGUAGES,
    numbering=NUMBERING,
)
