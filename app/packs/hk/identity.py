"""Hong Kong: the Business Registration Number (BRN) and the registrations a trading house holds
(#48). Sources read 2026-12-10, every datum still to verify by an expert (TICKET_STANDARD §10):

- BRN: "the first 8 digits of the Business Registration Certificate number", assigned by the
  IRD's Business Registration Office (IRD form IR1263A notes, 12/2023); the entity TIN for AEOI
  is "8 numerals at the front of BR certificate number" (IRD AEOI TIN page). No check digit is
  published on either page.
- Profits tax file number: "{2-digit prefix}/ {8-digit Business Registration number}, e.g.
  01/23456789" (IRD iXBRL data preparation tools user guide).
- Business registration certificates are valid one year, or three years when the operator
  selects it (IRD "Business Registration Certificate for 3 years").
- Dutiable commodities licences (C&ED): "A licence is valid for one year" (User Guidebook for
  Dutiable Commodities, July 2024, 4.2.3); a trader may hold several (import and export,
  warehouse, manufacturer: 4.1.1).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, RegistrationType, TaxIdType, check_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, failed, passed

IR1263A: Final = "https://www.ird.gov.hk/eng/pdf/ir1263a.pdf"
AEOI_TIN: Final = "https://www.ird.gov.hk/eng/tax/aeoi/res_tin.htm"
UBI: Final = "https://www.ird.gov.hk/eng/tax/bre_ubi.htm"
IRD_FILE_NUMBER: Final = (
    "https://www.ird.gov.hk/eng/tax/ixbrl/user_guide_of_IRD_data_preparation_tools.pdf"
)
BR_THREE_YEARS: Final = "https://www.ird.gov.hk/eng/tax/bre_brc.htm"
DC_GUIDEBOOK: Final = (
    "https://www.customs.gov.hk/hcms/filemanager/en/content_184/"
    "User_Guidebook_for_Dutiable_Commodities_en.pdf"
)
DC_LICENCES: Final = (
    "https://www.customs.gov.hk/en/service-enforcement-information/trade-facilitation/"
    "dutiable-commodities/about-licences/index.html"
)

BRN_HINT: Final = "8 digits"
PROFITS_TAX_FILE_HINT: Final = "2-digit prefix / 8-digit BRN, e.g. 01/23456789"
BRN_RE: Final = re.compile(r"\d{8}")
PROFITS_TAX_FILE_RE: Final = re.compile(r"(\d{2})/(\d{8})")
_SPACES: Final = re.compile(r"\s+")


def validate_brn(raw: str) -> Result[str]:
    """The BRN: 8 digits, spaces, dashes, dots and slashes ignored.
    TODO(verify): BRN is 8 digits with no check digit; dummy BRNs with an alphabetic prefix
    (Companies Registry, companies exempt from business registration) are refused."""
    return check_tax_id(
        raw,
        name="Business Registration Number",
        hint=BRN_HINT,
        pattern=BRN_RE,
        checksum_status=ChecksumStatus.NONE,
    )


def validate_profits_tax_file(raw: str) -> Result[str]:
    """The IRD profits tax file number `NN/NNNNNNNN`: a 2-digit prefix, a slash, then the BRN.
    Spaces are ignored; the slash is kept, since without it the prefix can't be told apart."""
    name = "Profits tax file number"
    value = _SPACES.sub("", raw)
    if not value:
        return failed(ValidationCode.REQUIRED, field=name)
    match = PROFITS_TAX_FILE_RE.fullmatch(value)
    if match is None or not validate_brn(match.group(2)).ok:
        return failed(ValidationCode.TAX_ID_FORMAT, name=name, hint=PROFITS_TAX_FILE_HINT)
    return passed(value)


BRN: Final = TaxIdType(
    "BRN",
    "Business Registration Number",
    validate_brn,
    checksum=ChecksumStatus.NONE,
    hint=BRN_HINT,
)

REGISTRATIONS: Final = (
    # TODO(verify): BR certificate validity of one or three years; certificate number free text
    RegistrationType(
        "BR_CERTIFICATE",
        "Business Registration Certificate",
        hint=(
            "the certificate number as printed; its first 8 digits are the BRN. Valid one year, "
            "or three years if selected"
        ),
        expires=True,
    ),
    # TODO(verify): IRD profits tax file number shape NN/NNNNNNNN
    RegistrationType(
        "PROFITS_TAX_FILE",
        "Profits tax file number (IRD)",
        validate_profits_tax_file,
        hint=PROFITS_TAX_FILE_HINT,
    ),
    # TODO(verify): dutiable commodities licences valid one year; licence number free text
    RegistrationType(
        "DUTIABLE_COMMODITIES_LICENCE",
        "Dutiable commodities licence (C&ED)",
        hint=(
            "liquor, tobacco, hydrocarbon oil or methyl alcohol: import and export, warehouse or "
            "manufacturer's licence, as issued by C&ED; valid one year"
        ),
        expires=True,
        multiple=True,
    ),
)
